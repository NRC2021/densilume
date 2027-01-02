# Lumenosity — User Manual

Lumenosity is a Linux desktop application for scanning
film on an Epson Perfection V550, converting the negative to a
positive with existing converter tools, comparing the results side by
side, and archiving the best one with a verifiable manifest. It
orchestrates tools that already exist on your machine and is honest
about what the hardware can and cannot do. Button labels quoted in
backticks appear exactly as shown.

## What the app can and cannot do (read this first)

- **Capture is 8-bit.** 16-bit/48-bit acquisition fails repeatably on
  this scanner path and is locked out — the owner declined the
  2026-11-29 re-test, so ADR-0006's verdict stands. The converters
  upconvert bit depth themselves (NegPy writes 16-bit output from an
  8-bit scan), and since release 1.0.1 the Scan pane can also write
  16/48/64-bit output files as honestly-labeled upconversions — see
  [Output bit depth](#output-bit-depth). See
  `docs/decisions/ADR-0006-scope-and-parity.md`.
- **No infrared (ICE) dust removal; multi-exposure is software-emulated.**
  No IR channel is exposed by this scanner path (probed 2026-11-29) —
  there is no Digital ICE and no AI anywhere in this app. Dust
  handling is software-only: `Smart Heal` in the preview window
  (software defect detection + repair on pixels only), Negative Vibes
  and FilmScanKit — `negative_vibes` has it in its pipeline,
  `filmscankit` writes a defect-mask PNG alongside the output. Clean
  the film before scanning — the app cannot recover what was never
  captured.
  Multi-exposure is available as multi-pass capture: passes at
  shifted brightness, auto-aligned and merged in software
  (ADR-0007) — not a hardware exposure mode. Noise reduction is
  available as multi-sampling: N identical passes aligned and
  averaged (the noise falls by about √N — the random part of it; any
  fixed pattern in the scanner's own response does not average away)
  — not a hardware noise filter.
- **Only one application may use the scanner at a time.** Close any
  other scanning app (such as `iscan`) before scanning here. **After
  a failed scan, power-cycle the scanner and wait for a solid green
  light** before trying again.

## Your first scan to archived positive in ten steps

1. **Launch the app.** Run `python3 -m studio` from the repository
   root, or the launcher `~/.local/bin/lumenosity` created
   by `./install.sh`. The window "Lumenosity" opens on the
   **Capture** workspace. The buttons along the top switch between the
   four workspaces: **Capture** (the Scan and Calibration panes),
   **Library** (the Library and Compare panes), **Develop** (the Edit and
   Convert panes) and **Export**. The `Jobs` button opens the Queue pane
   in a drawer at the right edge.
2. **Verify the scanner is ready.** On Capture's `Scan` view, "Scanner
   Status" (and the light in the status bar) should read `Epson
   Perfection V550 — Ready`. If not, click
   `Refresh` (see Troubleshooting if it does not recover).
3. **Set resolution and source.** Under "Scan Settings", pick a
   `Resolution` (400 dpi to start) and a `Source`: `Flatbed` for
   prints, `Transparency Unit` for film, which reveals a `Film Type`
   row (`Negative Film` for color negatives). Leave `Output Bit
   Depth` on `8-bit RGB (no conversion)` for now — capture is 8-bit
   either way (see [Output bit depth](#output-bit-depth)).
4. **Choose the destination and scan.** Click `Save to…`, pick where
   the TIFF goes (the last folder is remembered), then `Start Scan`;
   the status ends at `Scan complete: <path> (<size> MiB in
   <seconds>s)`.
5. **Develop's Convert view has your scan.** A finished scan is handed to
   Convert automatically — the "Input Scan" row shows the file, in the
   **Develop** workspace's `Convert` view. (Library double-clicks land
   here too; a file opened with the file manager's "Open With" opens in
   Develop's `Edit` view and is Convert's input as well.) To convert a
   different TIFF, click that row (tooltip `Choose the input TIFF scan`);
   `Ctrl+O` opens files in Develop's `Edit` view, not here.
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
    `<destination>/lumenosity_<YYYYMMDD_HHMMSS>/`: a copy of the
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
`~/.local/share/densilume`, with a launcher at
`~/.local/bin/lumenosity` and a `.desktop` entry so the
app appears in your applications menu. Make sure `~/.local/bin` is on
your `PATH` to use the launcher from a terminal: the command is
**lumenosity**. Running `./install.sh` again updates the app: it
replaces only the installed program files. The app was called
Densilume before. An install made before the rename left the launcher
`~/.local/bin/densilume`, a menu entry and an icon under that name;
`./install.sh` removes them, so the menu shows the app once and the old
command is gone. It removes only the ones an earlier `./install.sh`
wrote: a file of your own under one of those names is left as it is,
and the installer prints a line naming it. A file type that opened
with the old menu entry by default, or listed it under Open With, now
uses Lumenosity instead; the installer prints what it moved. A dock
shortcut to the old entry goes with it: pin Lumenosity again. The
program, settings and archive folders keep their old names for now.
`./uninstall.sh` removes the program files, the launcher, the menu
entry and the icon, under the new name and the old one (again, only
the old-name files an earlier install wrote). It also removes the
`.studio.new` and `.studio.old` folders that an update which did not
finish can leave beside the program files, with a line for each. Both
keep your settings (`~/.config/densilume`) and your
archive of projects, rolls, ratings and tags (`archive.db` in
`~/.local/share/densilume`); when your archive is in that folder, the
uninstaller ends with "Note: your archive (projects, rolls, ratings
and tags) was left in place at" and the folder. Delete those folders
yourself for a full reset.

### Running from a repo checkout

No install step is needed — from the source tree, `python3 -m studio`
starts the same application (useful for development or if you prefer
to install nothing).

### First run

The window opens (about 1200 × 800) on the **Capture** workspace, on
its Scan pane. It has three parts:

- **Along the top**, four workspace buttons: `Capture`, `Library`,
  `Develop` and `Export` (`Ctrl+1` to `Ctrl+4`; each button's tooltip
  names its key, such as `Switch to Capture (Ctrl+1)`). At the right
  end are the `Jobs` button (tooltip `Show or hide Jobs (Ctrl+J)`) and
  the `Menu` button (tooltip `Main menu`), which has **About** and
  **Quit**.
- **In the middle**, the workspace. Each one holds the panes of the
  earlier window unchanged, as views, with a small switch over them:
  Capture has `Scan` and `Calibration`, Library has `Browse` (the
  Library pane) and `Compare`, and Develop has `Edit` and `Convert`.
  Export holds the Export pane. A workspace keeps the view you picked
  last while the app runs.
- **Along the bottom**, the status bar: the scanner's light, and the
  job that is running, or `No jobs running` when none is (more below).

The `Jobs` button, or `Ctrl+J`, opens the Jobs drawer at the right edge.
It holds the Queue pane with its three modes, under the title `Jobs`,
and closes with the same button, `Ctrl+J` or its own close button
(`Close Jobs`). It opens from every workspace. When the window is at
least 1,500 pixels wide the drawer sits beside the workspace; when it
is narrower, the drawer lies over the workspace, and clicking a
workspace button closes it, even the button of the workspace already on
screen. Below 900 pixels wide, the workspace buttons move to a bar along
the bottom of the window.

`Ctrl+Q` quits. `Ctrl+W` closes the window; as it is the app's only
window, that ends the app too. In the Preview window, `Ctrl+W` closes
the Preview window and keeps its exposures. `Ctrl+O` shows Develop's
Edit view and opens its `Open Files…` chooser (it used to open the
Convert pane's). `F1` or `Ctrl+?` opens the shortcuts dialog inside the
window; it lists every key once, under `Workspaces`, `Scanning and
files`, `Editing`, `Window` and `Preview window`. (With a libadwaita
older than 1.8 the same list shows as a plain message headed `Keyboard
Shortcuts`.) `Ctrl+5` to `Ctrl+8` do nothing any more.

The status bar's light says what the Scan pane's `Scanner Status` row
says, in the same words: `Checking…` while the scanner is being looked
for (at start and after `Refresh`), `Epson Perfection V550 — Ready`,
`Scanner detected but not ready`, `No scanner detected` or `Scanner
check failed`. Point at it to see the row's second line, such as the
device name or what to do next. The light's colour is never the only
sign: its words are always beside it. While a scan uses the scanner
(`Start Scan`, `Preview`, the Preview window's `Test Scan`, `Scan
Selected Exposures…` and `Scan & Archive`, or `Run Scan Jobs`) the
light says `Scanning…`.

Beside the light, the status bar shows the newest job that is running,
in the words its pane shows, such as `2 of 5 converters finished` or
`1 of 4 files saved` (each with "…" while it runs), or `Exporting…`.
The jobs it shows are Convert's `Convert` and `Convert Selected Frames`,
the Jobs drawer's `Run Queue`, `Apply Preset` and `Run Scan Jobs`, the
scans above, Edit's `Apply Preset to All Files…` and `Export Archive`.
For `Convert Selected Frames` it shows the conversions, such as `1 of 4
conversions finished`; the frames are cut out of the scan first, in one
quick step the status bar does not show. When the job ends, its pane
shows the summary (such as `Done — 5 of 5 converters finished`) and the
status bar goes back to `No jobs running`.

When the window is smaller than a pane, the pane scrolls both ways and
its heading stays in place.

On a smaller screen, such as a 1366 × 768 laptop, the window and the
Preview window open smaller, so they fit inside the screen. The window
can be made much smaller than any pane; the pane then scrolls. The
Edit pane, with a picture open, and the Preview window fit the width of
a 1366-pixel-wide screen without scrolling: when the window is too narrow for a row of buttons, the
row goes on to a second line, and no button is hidden. A long file
name in the Edit pane's file list goes on to more lines as well. The
settings column beside the picture is never wider than 520 pixels; the
picture gets the rest of the width.

#### The loading screen

While the app starts, a dark overlay covers the workspace and the
Jobs drawer.
In front of it, a card shows a spinner, the heading `Starting
Lumenosity…` and a list of what the app is checking. The five
checks run at the same time, and each adds a line when it starts and
another when it finishes:

| Check | While it runs | When it finishes |
|---|---|---|
| The scanner | `Looking for the scanner…` | `Scanner ready: <model>`, `Scanner found but not ready — see Capture` or `No scanner detected` |
| The converters | `Checking the converters…` | `Converters: <n> of <total> available` |
| 48/64-bit output | `Checking 48/64-bit output support…` | `48/64-bit output: available` or `48/64-bit output: not available` |
| Noise reduction | `Checking noise reduction…` | `Noise reduction: edge-preserving (filmscan venv)` or `Noise reduction: median-filter fallback — <reason>` |
| Local contrast | `Checking local contrast…` | `Local contrast: CLAHE (filmscan venv)` or `Local contrast: PIL fallback — the filmscan venv cannot run CLAHE` |

A check that goes wrong adds a warning line instead, such as
`Scanner check failed: no answer after 45 s`, and the app carries on
without that answer. The overlay disappears once all five checks have
finished, usually within a few seconds; the slowest case is about 30
seconds, when the scanner does not answer. Until then the panes, and
the shortcuts that act on them (`Ctrl+O`, `Ctrl+S`, `Ctrl+P`, `Ctrl+E`,
`Ctrl+Z`, `Ctrl+Shift+Z` and `Escape`), do not respond. The header, the
status bar and the navigation keys stay usable: you can switch
workspaces (`Ctrl+1` to `Ctrl+4`), open or close Jobs (`Ctrl+J`), show
the shortcut list and close the window.

The checks no longer hold up the window, so the desktop no longer
reports the app as "not responding" while it starts.

Choices are remembered in `~/.config/densilume/settings.json`,
written on every change: scan resolution and source (defaults 400 dpi,
Flatbed), the output bit depth (8-bit), the preview quality
(`Detailed (400 dpi)`), the multi-pass defaults new exposures start
from (switch off, extra-pass brightness offset −40), the adapter
checkboxes on Convert and Queue (NegPy and
darktable pre-checked on Queue), the contact-sheet toggle and its
JPEG quality (on, 95), the export color profile and custom profile
path (sRGB, none), and your last-used folders (scan output, export
destination, Library, input). The file is plain JSON and safe to
delete — see Troubleshooting for a reset. Per-exposure settings
(brightness, contrast, multi-pass, levels, film profile, sharpening,
grain, Smart Heal, white balance) live with the exposures and are not
stored in this file — but they are saved beside a capture as its
recipe sidecar when the exposure is scanned with adjustments (and on
demand with `Save Settings to Capture`); see
[Saved settings (recipes)](#saved-settings-recipes).

### Opening scans from the file manager ("Open With")

Right-click a scan and choose **Open With → Lumenosity**:
a single TIFF (`.tif`/`.tiff`) opens in the Edit pane (the
**Develop** workspace's `Edit` view), and it is also the Convert pane's
input — and the "original" Export will archive alongside the
positive; multiple TIFFs load onto the Queue pane for batch
processing, and the Jobs drawer opens to show them; files that are not
TIFFs are skipped with a toast explaining why (`Not a TIFF scan — only
.tif/.tiff files can be opened`, or `N files skipped — only .tif/.tiff
scans can be opened` for several). See
[Editing existing files (the Edit pane)](#editing-existing-files-the-edit-pane).

### How the app reports progress, problems and questions

Every pane tells you things the same way:

- **Progress** is one sentence that counts what has finished, the same
  sentence while the work runs (ending in "…"), when it is done and
  when you stopped it: for example `3 of 8 files converted` while the
  Queue runs, `Done — 8 of 8 files converted` at the end, `1 failed`
  added after a comma when something failed, and
  `Stopped — 3 of 8 files converted. The conversion already running finished first.`
  after a stop. The Convert pane counts converters, the Queue counts
  files, and Scan Jobs counts exposures.
- **When something finishes**, a short notification (a toast) appears
  at the bottom of the window for a few seconds.
- **When something goes wrong**, a banner appears across the top of
  the pane, under its title. It says what went wrong and what to do
  next, and it stays until you click its `Close` button or start that
  same action again; starting something else leaves it there. When
  several things went wrong, the newest is shown, and closing it brings
  back the one before. A very long reason is shortened on screen: rest
  the pointer on the banner to read all of it. If it happens in a pane
  you are not looking at, a notification names the problem and where
  to look: `{problem} — see {place}`, where the place is the pane's
  workspace or the Jobs drawer, such as "Export failed: disk full —
  see Export" or "darktable failed — see Develop". The preview window has the
  same banner at its top. Smaller notes, such as a click outside the
  picture or a live preview that could not be drawn, stay in the
  status line.
- **Before something that cannot be undone** — deleting a saved layout
  in the preview window, and `Clear Queue` in the Jobs drawer — the app
  asks first. `Cancel` is the default answer and changes nothing.
- **File choosers** are the desktop's own file dialog. Closing it
  without choosing changes nothing; in the rare case the dialog itself
  cannot open, a notification says
  `The file chooser could not open: <message>`.

Names are shown exactly as written everywhere, including names with
"&" or "<" in them.

## Scanning workflow

*Screenshot: Scan pane with a ready scanner — TODO (to be captured on a desktop session)*

### Scanner status

"Scanner Status" reads `Checking…` while the app looks for the
scanner (at startup, and after `Refresh`), then shows one of three
states. A coloured light beside the words shows the same state — green
when ready, amber when not ready, red when no scanner is found or the
check failed, grey while checking — and is never shown without its
words; a screen reader reads the light as `Scanner status` followed by
those words.

1. **`Epson Perfection V550 — Ready`** (device name beneath) —
   `Start Scan` is enabled.
2. **`Scanner detected but not ready`** — a device is visible but the
   backend cannot confirm a healthy V550 (e.g. an "unknown model"
   report). Power-cycle, wait for the solid green light, `Refresh`.
3. **`No scanner detected`** — connect the scanner, power it on,
   click `Refresh`.

If the check itself fails (for example, the scanner does not answer
in time), the row reads **`Scanner check failed`** and its subtitle
gives the reason and asks you to click `Refresh`. `Refresh` runs in
the background: the window keeps responding while it waits, and the
button is greyed out until the answer arrives. `Start Scan` and
`Preview` are greyed out too while it checks, so no scan can start
alongside it. While a scan is running (here, in the preview window or
in Scan Jobs), `Refresh` leaves the scanner alone and shows
`The scanner is busy — click Refresh when the scan has finished`.

### Scan settings

The group's description reads `Capture is always 8-bit, the most this
scanner can deliver; the output bit depth is upconverted after the
scan.`

- **`Resolution`**: 400, 800, 1600, or 3200 dpi; remembered between
  runs.
- **`Source`**: `Flatbed` (prints, documents) or `Transparency Unit`
  (film). The Transparency Unit reveals a **`Film Type`** row —
  `Negative Film` or `Positive Film` — passed to the scanner backend.
- **`Output Bit Depth`**: what the OUTPUT file contains — `8-bit RGB
  (no conversion)`, `16-bit grayscale`, `48-bit RGB (16-bit per
  channel)` or `64-bit RGBA (16-bit per channel)` (the 48/64-bit
  options appear only when the FilmScanKit venv is present; they are
  added, and a saved 48/64-bit choice is restored, once the startup
  check has found it). The
  row's subtitle is the honest contract: `Capture is 8-bit (verified
  V550/epkowa limit); output files are upconverted after the scan.`
  See [Output bit depth](#output-bit-depth) below.
- **`Preview Quality`**: what the `Preview` scan means — `Detailed
  (400 dpi)` (the default), `Fast (preview mode)` or `Ultra (800
  dpi)`. See [The preview window](#the-preview-window-preview).
- **`Save to…`**: click to choose the output TIFF (suggested name
  `lumenosity_scan.tiff`; the last folder is remembered). Pick a
  real location — the default under `/tmp` is wiped on reboot.
- **`Batch name (optional)`**: a name for this batch of scans (e.g.
  band name + date). When set, every output lands in a matching
  folder, numbered (see [Named batches](#named-batches)); when empty,
  today's naming is kept. The name is sanitised into a safe folder
  name — characters outside letters, digits, `.`, `_` and `-` become
  `-`.

`Start Scan` always covers the full platen (215.9 × 297.2 mm); for
individual exposures use the preview window (`Preview`, described
below) — it scans just the exposure regions you select.

### Output bit depth

The `Output Bit Depth` row controls what the OUTPUT file contains —
not what the scanner captures. Capture is always 8-bit (a verified
V550/epkowa limitation; the owner declined the 2026-11-29 re-test, so
ADR-0006's verdict stands); deeper files are upconversions performed
after the scan, and the row's subtitle says exactly that: `Capture is
8-bit (verified V550/epkowa limit); output files are upconverted
after the scan.`

- **`8-bit RGB (no conversion)`** — the scan writes straight to your
  chosen file, byte-for-byte.
- **`16-bit grayscale`** — each 8-bit value is widened (×257) onto
  the full 0–65535 range and saved as a 16-bit TIFF.
- **`48-bit RGB (16-bit per channel)`** / **`64-bit RGBA (16-bit per
  channel)`** — 16 bits per channel, written via the FilmScanKit
  venv's tifffile backend; these options appear only when that venv
  is present.

With a depth other than 8-bit selected, the scan itself is captured
to `<your choice>_capture8.tiff` (for example
`lumenosity_scan_capture8.tiff`) and the converted deep file
takes the name you chose. The 8-bit capture is preserved on disk,
never modified, and the completion status names both files — `Scan
complete: <path> (16 × 16 × 16-bit, upconverted) — 8-bit capture
preserved at <capture path> (<size> MiB in <seconds>s)` for a
48-bit RGB output. Every converted file also carries the
upconversion note in its TIFF description tag.

**Noise reduction by averaging keeps its precision.** One case is not
an upconversion: an exposure scanned with `Noise reduction by
averaging` (`2 passes`, `4 passes` or `8 passes`) in the preview
window or a scan job, with no software adjustments, and a 16-, 48- or
64-bit output. Its deep file is made from the passes themselves, not
from the 8-bit average. Averaging N passes measures tones that fall
between the 8-bit levels; each 16-bit value is the mean of the aligned
passes × 257, rounded, so those in-between tones survive (in an
upconversion every value is a multiple of 257). A tone every pass
agrees on lands exactly where the upconversion would put it, and
`16-bit grayscale` averages each pass's grey value. The 8-bit average
beside it (`*_capture8.tiff`) is exactly the file it always was. The
deep file's TIFF description tag says what it is, with the real pass
count: `Averaged from 4 aligned 8-bit passes (mean, Lumenosity).
Capture is 8-bit (verified V550/epkowa limit); the extra precision
comes from averaging the passes after the scan.` Capture is still
8-bit; nothing here is a 16-bit capture. Measured on real V550 passes
at 1600 dpi (2026-12-21): 49% of the 16-bit values fall between the
8-bit levels with 2 passes, 75% with 4 and 87% with 8.

- An exposure **with software adjustments** keeps the upconversion:
  the adjustments still run in 8 bits, so its deep file is widened
  from the 8-bit `_adjusted` file and labelled as an upconversion,
  until 16-bit processing exists.
- **Without the FilmScanKit venv** (it does the alignment), the deep
  file is made and labelled as an upconversion, exactly as before. The
  same happens if averaging into the deep file fails for any other
  reason.

### Running a scan

Click `Start Scan`. The button disables, the status reads `Scanning…`,
and a progress bar pulses while the scan runs in the background (the
window stays responsive; acquisition gives up after 600 seconds). On
success: `Scan complete: <path> (<size> MiB in <seconds>s)`, and the
scan is handed to Convert. On failure, the banner at the top of the
pane reads `Scan failed: <reason>` followed by the next step: `If the
scanner stopped answering, power-cycle it, wait for a solid green
light and click Refresh; otherwise check the Save to… folder and scan
again.` A failed `Preview` reads `Preview scan failed: <reason>` with
the same next step. If the scan worked but the conversion to a deeper
`Output Bit Depth` failed, the status reads
`Scan captured (8-bit) at <path>` and the banner reads
`The depth conversion failed: <reason>` followed by `The 8-bit capture
is untouched at <path>; use it, or choose another Output Bit Depth and
scan again.` Only one app uses the scanner at a time; close `iscan`
first.

**A second scan never replaces the first.** Without a batch name, the
first `Start Scan` after you choose a file under `Save to…` writes
that file (the save dialog has already asked before replacing one
that exists). Every later `Start Scan`, and any scan to a file that
already exists without a fresh choice in the dialog, is saved under the
next free name beside it: `lumenosity_scan_002.tiff`, then
`lumenosity_scan_003.tiff`, and so on. At a deeper bit depth its 8-bit
capture takes the same number (`lumenosity_scan_002_capture8.tiff`), so
a deep file and its capture always come from the same scan. The
completion status names the file actually written, and that file is
the one handed to Convert. Nothing already on disk is overwritten.
On a drive that ignores letter case (a USB stick or memory card
formatted exFAT or FAT, for example), a file whose name differs
only in case is the same file, so it counts as taken: scanning
`roll.tiff` beside an earlier `Roll.tiff` saves `roll_002.tiff`. On a
drive that keeps case apart, `roll.tiff` and `Roll.tiff` stay two
different files, as before.
With a batch name, scans are numbered inside the batch folder instead
(see [Named batches](#named-batches)).

Inside Lumenosity, too, only one scan runs at a time. While another
scan is running, `Start Scan` and `Preview` (and Ctrl+S / Ctrl+P)
start nothing. While the Jobs drawer's `Scan Jobs` is scanning, the
status reads `The scanner is busy with another scan`; while the
preview window is scanning, it reads `The preview window is scanning —
stop it first.` Click again once that scan has finished.

### Named batches

Naming a batch (the `Batch name (optional)` field in Output) is for
the "one folder per roll/session" workflow — a matching folder, every
output numbered inside it:

- The name is sanitised into a safe folder name: surrounding
  whitespace is trimmed, runs of characters outside letters, digits,
  `.`, `_` and `-` (spaces, accents, `/`, …) become a single `-`,
  leading/trailing `.` and `-` are dropped, and the name is capped at
  64 characters. `..` or `.hidden` never survive — the name can never
  escape its folder — and if nothing valid is left the field counts
  as empty.
- The folder `<name>/` is created next to your chosen scan output
  (`Save to…`), and the outputs are `<name>_001.tiff`,
  `<name>_002.tiff`, … — one index per scan (per exposure in the
  preview window), continuing across scans. The counter is remembered
  across app restarts for the same batch name.
- A failed scan never reuses or overwrites: its number is simply
  skipped, so a gap in the numbering means a scan failed (the status
  bar says why) — it does not mean a file went missing.
- Auxiliary files keep the same index and their usual suffixes:
  `<name>_001_capture8.tiff`, `<name>_001_p1.tiff` / `_p2.tiff`,
  `<name>_001_adjusted.tiff`.
- With the field empty (or sanitising to nothing), everything behaves
  exactly as before: `<stem>_exposureNN.tiff` in the folder of your
  chosen output.

### The preview window (`Preview`)

*Screenshot: preview window with hand-drawn exposures — TODO (to be captured on a desktop session)*

For scanning a strip exposure by exposure, click `Preview` (next to
`Start Scan`, or press Ctrl+P; it is enabled only when the scanner is
healthy). This opens a separate, non-modal window titled `Preview —
Lumenosity` — the owner chose "kinda like SilverFast but
more user friendly" (ADR-0009) — and scans the source area: the whole
platen on `Flatbed`, the backlit Transparency Unit film area
(68.58 × 242.316 mm) on `Transparency Unit`. The preview file is
disposable, at `~/.cache/densilume/preview.tiff`, and is
rewritten on every `Preview` click. While it scans, the status reads
`Scanning a preview of the whole platen…`. Closing the window hides
it — your exposures and their settings survive.

**Preview quality.** The `Preview Quality` row on the Scan page
chooses what "preview" means: `Detailed (400 dpi)` (the default) is a
true 400-dpi scan of the source area (~20–35 s); `Fast (preview
mode)` uses the scanner's own preview mode — quicker to deliver but
lower resolution, and its TIFF dpi tag is not trustworthy (the app
computes the real per-axis DPI itself and uses the tag for reporting
only); `Ultra (800 dpi)` is a true 800-dpi scan, sharp enough to
pinpoint frames — a full Transparency Unit area takes ~60–120 s.

**The three tools.** The `Tool:` row selects what a left-drag does:

- `Draw` (default) — drag empty space to draw an exposure box; drag
  inside a box to move it; drag its corner handles to resize;
  double-click a box to zoom to it. Escape cancels a half-drawn box
  and Delete removes the selected exposure. Moving or resizing a box
  leaves its neutral-point markers (see `White balance` under the
  adjustment cards) on the spot of film they were picked from: they
  stay put while you drag, and when you let go each one is stored
  against the box's new position. A marker the box no longer covers
  is removed, and the status line says `Removed N neutral point(s) now
  outside the exposure box — white-balance gains unchanged: R … · G …
  · B ….` The white balance itself never changes when a box moves,
  even if every marker is removed: the gains stay, shown without
  points, until you add, move or remove a point (each of which
  recomputes them from the points the exposure then has) or press
  `Reset`.
- `Pan` — drag to move the view; no Ctrl key or middle button is
  needed (Ctrl+drag and middle-drag still pan in every tool).
- `Pick Color` — click to read the pixel under the cursor: the status
  bar shows `RGB(r, g, b) at (x mm, y mm)`, and `Use as white balance`
  computes per-channel gains for the selected exposure (with no
  exposure selected they become the default for new ones); `Reset` in
  the `White balance` row clears them. When the picked pixel lies inside
  the selected exposure's box, `Use as white balance` replaces all of
  that exposure's neutral points with this one, shown as marker `1`
  (see `White balance` under the adjustment cards). The gains are
  computed the same way as before, from that one pixel. Outside the
  box it stores the gains with no marker, as before. The status bar
  shows the scanned colour, but the gains always fit what the white
  balance receives: with `Negative conversion` on, that is the
  converted colour, inside the box or outside it. A click reads the
  spot where the button went down; a press that moves the pointer more
  than 4 screen pixels before you let go is a drag and reads nothing.
  The same holds for the `Add Point`, `Pick Black Point`, `Pick White
  Point` and `Pick Hue` pipettes.

The scroll wheel always zooms at the cursor. The zoom controls are
zoom out / zoom in (the magnifier icons), `Fit` (the whole preview in
view) and `100%` (pixels at 1:1).

**Detect Frames and Sensitivity.** `Detect Frames` re-runs detection
on the current preview (no new scan) and turns the result into
editable exposures. Detection finds individual photos inside strips
(strip bands first, then photo regions), with gaps and minimum sizes
in millimetres, degenerate slivers rejected, and blank/unexposed
strips contributing zero photos. The `Sensitivity: 50` button opens a
slider (0–100, default 50): higher finds more, smaller boxes; lower
is stricter. On success the status reads `N exposures detected —
refine the boxes or draw your own`. When nothing is found it explains
why — `No exposures detected (…) — adjust the strip placement so gaps
between frames are visible, raise the sensitivity, or draw boxes by
hand` — and hand-drawn boxes remain the reliable path.
Auto-detection is a helper, not the workflow.

**Saved frame layouts.** The `Layouts:` controls (next to `Detect
Frames`) save the current exposure boxes as a named layout and load
them back in one click — handy when the same holder comes back roll
after roll. `Save…` asks for a name and optional notes and writes one
small JSON file per layout under `~/.config/densilume/layouts/` (the
name is sanitised into a safe file name just like batch names); the
status confirms `Layout "NAME" saved (N exposure boxes).`. `Load`
replaces the current exposure boxes with the chosen layout and the
status reads `Layout "NAME" loaded — N exposure boxes (per-exposure
settings reset).` — boxes outside the scan area are clamped into it
and the status notes `M boxes clamped to the scan area`. `Rename…`
and `Delete` act on the chosen layout. `Delete` asks first —
`Delete layout "NAME"?` with `Its saved exposure boxes are deleted.
Your scans are never touched.` — and only its `Delete` answer deletes;
`Cancel` keeps the layout. The status then confirms
`Layout "NAME" deleted.`.
Layouts store GEOMETRY only: the boxes in millimetres plus the scan
source they were saved under (and your optional notes); per-exposure
settings — brightness, contrast, multi-pass, levels, film profile,
sharpen, grain, Smart Heal, white balance — are NOT stored and reset
to their defaults on load. Loading needs a preview (`Load a preview
first — layouts are placed in preview millimetres.` otherwise), with
no boxes to save the status says `Nothing to save — draw or detect
exposure boxes first.`, and a missing or broken layout file is
reported in the status line instead of crashing anything. No scan
file is ever created, read or modified by this feature.

**Built-in starter layouts.** The dropdown also lists nine built-in
layouts — marked with a ` (built-in)` suffix, after your saved ones —
for the holders measured on the owner's Epson V550:

- `Epson 35mm strip — lane 1` and `Epson 35mm strip — lane 2` — six
  24.82 × 36.0 mm boxes per lane for 35 mm strips in the Epson film
  holder (measured).
- `Epson 120 6×6 — 3 frames`, `Epson 120 6×4.5 — 4 frames`,
  `Epson 120 6×7 — 3 frames` and `Epson 120 6×9 — 2 frames` — roll
  film in the Epson 120 holder (6×6 measured; the other three are
  nominal format math on the measured 120 aperture — no rolls of
  those sizes were available to measure).
- `Epson 4-up mounted slides` — four 51.4 × 51.3 mm boxes on the
  measured mount windows of the slide side (register C — the same
  35 mm holder flipped upside down). The boxes cover the whole
  50 mm mount window: crop tighter to the image after loading if
  your slides are mounted consistently (measured).
- `Lomo 35mm — sprockets (full-bleed)` — the contact-sheet look: the
  whole strip width including both perforation rails (nominal).
- `Lomo 35mm — clean frames` — clean crops of the image area only
  (nominal).

Every built-in carries its honest label in the layout notes: what was
measured (with the date) and what is nominal. The nominal ones mean
it — the boxes are a starting grid: nudge the boxes after loading, or
load, adjust and `Save…` your own copy. Built-ins can't be renamed
or deleted — the status says `Built-in layouts can't be renamed or
deleted — load it and use Save… to keep your own copy.` — but
`Save…` under a built-in's name is allowed and creates your own
layout file; the dropdown then shows yours first and the built-in
with its suffix.

**Where the boxes come from — holder notes.** The Epson holders
engage registers on the scanner body — A (35 mm strips) and C
(slides: the same 35 mm holder flipped upside down), B (120). The
35 mm holder's two sides were both measured on 2026-12-01. Engaging
the register is the difference between 0.13 mm and 7.4 mm of drift:
the same strip re-seated at its register repeated to 0.13 mm, while
seating without one drifted 7.4 mm. And the lid closing does not
mean the holder is registered — a holder at the wrong register
looked closed but was measured 86 mm off. 35 mm strip frames sit by
their leader length, not by the register: different strips were
measured about 9 mm apart, so the strip layouts' frame grid is
nominal (save a layout for your own strips — same-strip repeatability
was measured at 0.13 mm). The Lomo magnetic carrier holds the film
at a constant height above the glass — the owner finds it visibly
sharper on the V550 than the film sagging in the Epson holder (user
experience, not a spec claim) — but the carrier has no register at
all: each load scattered the film about 8 × 11 mm (threading and
placement coupled), so its two layouts are nominal starting grids.
The slide layout's boxes cover the measured mount windows; tightening
them to the image aperture wants mounted slides on the glass to
measure, so crop to taste after loading.

**The exposure list.** Every exposure is listed under "Exposures",
labeled `Exposure 1 — 36.5 × 24.0 mm` (its measured size at the
computed per-axis DPI). The group description is the contract:
`Tick the exposures to scan — each scans to its own file. Click a row
to select it for per-exposure settings.` The row's checkbox includes
or skips one, the delete button removes it, and `+ Add Exposure`
places a 36 × 24 mm box centered in the current view. The count at
the bottom right always equals the list length. Clicking a row (or a
box) selects the exposure — on the canvas and in the settings below.

**Per-exposure settings (always visible).** The sidebar splits into
two groups. `Exposure Settings` holds the CAPTURE settings; it is
always shown — with nothing selected it greys out and says `Select an
exposure (or add one) to adjust its settings.` With a selection it
names the exposure being edited and notes that adjustments are
written to NEW files at scan time — originals are never modified:

- `Brightness` and `Contrast` — capture shifts (−100..100) for this
  exposure only (not applied in `Scan once, split into exposures`
  mode — see below).
- `Multi-pass capture (auto-align and merge)` — scans a second pass
  at a shifted brightness (`Extra-pass brightness offset`, default
  −40), aligns it with the first — translation and rotation — in
  software, and merges the two into ONE file. Capture stays 8-bit;
  the align and merge are software, and the pass files
  (`_p1`/`_p2`) are kept on disk, never deleted (not available in
  `Scan once, split into exposures` mode — see below).
- `Noise reduction by averaging` (`Off`, `2 passes`, `4 passes`,
  `8 passes`) — noise reduction by averaging N passes: the exposure
  is captured N times at IDENTICAL settings, the passes are aligned
  to the first — translation and rotation — and averaged into ONE
  file. The honest law and cost are the row's tooltip: `Noise
  reduction by averaging N passes: identical passes are aligned and
  averaged, the noise falls by about √N (about half at 4 passes), and
  it costs N scanner passes of scan time. Capture stays 8-bit; the
  align and average are software.` The pass files (`_p1` … `_pN`) are
  kept on disk like multi-pass's, and the status summarizes what ran
  (per exposure: `noise reduction: averaged 4 passes`). With a 16-,
  48- or 64-bit `Output Bit Depth` and no software adjustments, the
  deep file keeps the finer tones the averaging measured instead of
  being upconverted from the 8-bit average (see [Output bit
  depth](#output-bit-depth)). Measured on
  the V550 (2026-12-01): the random noise fell by 2.4× at 4 passes
  (the √N law says 2), while the scanner's fixed pattern — mat
  texture and fixed-pattern response, which is identical in every
  pass — stayed put, exactly as averaging should behave. While it is
  set it **supersedes multi-pass**: `Multi-pass capture (auto-align and
  merge)` and `Extra-pass brightness offset` grey out and say why
  (`Multi-sampling supersedes multi-pass here: N identical passes are
  aligned and averaged instead of brightness-shifted passes.`) and
  stale multi-pass values are ignored. Not available in `Scan once,
  split into exposures` mode — the row greys out too (`Not available
  in "Scan once, split into exposures" mode — multi-sampling needs
  several captures, and one capture cannot be multi-sampled.`). With
  the row at `Off`, scanning behaves exactly as before.

`Adjustments` holds the fourteen SOFTWARE adjustments — `Negative
conversion`, the `Levels` card, the `Curves` card, `Selective colour`,
`Convert to black and white`, `Film profile`, the three `Colour
balance` cards, `Saturation` and `Vibrance`, `Adaptive contrast`,
`Sharpen`, `Grain reduction`, `Noise reduction`, `Smart Heal` (with
`Heal sensitivity`) and `White balance` — in the order listed below,
with the `Auto tone` rows between `Negative conversion` and the
`Levels` card: they work on the conversion's result and fill in
`Levels` and `Curves`. The `Restore faded colour` row comes right
after the `Levels` rows: it works on the picture `Levels` leaves and
fills in `Curves` and `Saturation` and sets `Colour balance` to neutral.

**Beginner and Expert.** Two buttons in the `Adjustments` header choose
how much of the panel you see; the Edit pane's panel has the same two.
`Beginner` (`Show only the essential controls`) shows the essentials
only: the `Negative conversion` switch and its `Auto` row (not `Film`
or the values below `Auto`), the `Auto tone` rows, the Levels
histogram (`Levels — drag the black / mid / white markers`) and its
`Black point`, `Mid gamma` and `White point` rows (no `Channel:` row
and no per-channel rows; the histogram shows the `RGB` view, so its
markers move the master levels), `Saturation` (not `Vibrance`), `White
balance` and `Sharpen`. `Auto tone` and a `Pick Black Point` or `Pick
White Point` click can give red, green and blue their own levels. In
Beginner, moving `Black point`, `Mid gamma` or `White point`, or
dragging a histogram marker, then moves each colour's own levels by the
same amount: the black and white points by the same number of levels
and the mid gamma by the same factor, each stopping at its limit. So
these rows and markers always change the picture, and the colour
correction stays. In Expert they set only the master values, which a
colour with its own levels does not follow. `Expert` (`Show every
control, each setting with a number field and a reset`) shows every
control, and every setting of every adjustment has a number field you
can type into.
Expert is the default. The choice is remembered across restarts, and
the Preview window's panel and the Edit pane's always show the same
mode: switching one switches the other. The two buttons work even
while no exposure is selected and the rest of the panel is greyed out.
Switching modes only hides or shows controls: a hidden control keeps
its value and still applies to the live preview, the scan and the
saved copy, and switching never changes or undoes a setting. Two
view settings are turned off in Beginner, because Beginner hides their
switches: `Show clipping` and Selective colour's `Show affected area`.
If one was on, its marks or mask go while you are in Beginner and come
back when you switch to Expert.

In Expert mode, the sliders of `Colour balance` and of `Saturation`
also have number fields, under the adjustment's own rows: `Shadows
(Cyan–Red)`, `Shadows (Magenta–Green)`, `Shadows (Yellow–Blue)` and the
same three for `Midtones` and `Highlights` (subtitle `Colour balance ·
-100 to 100`), and `Saturation` (subtitle `Saturation · -1 to 1`) and
`Vibrance` (subtitle `Saturation · 0 to 1`). A number field and its
slider always show the same value. A field that shows a value with
fewer decimals than the setting holds (a loaded 0.333 shows as 0.33)
keeps the exact value when you only click or tab through it; only
typing or the arrows change it.

**Reset.** Each number field has a reset button (tooltip `Reset to
default`) that puts that one value back to its default. On the Levels
per-channel rows (`Red levels`, `Green levels`, `Blue levels`) a
channel's default is to follow the master values, so the reset there
puts that channel back on the master levels — the same as ticking
`Use master levels`. Each adjustment
also has a `Reset` button (tooltip `Reset every {adjustment} setting to
its default`, for example `Reset every levels setting to its default`)
that turns the whole adjustment back off: on the `Negative conversion`
switch row, on the `Channel:` row of the Levels card, on the `Channel`
/ `Preset` row of the Curves card, on the `Selective colour` row, on
the `Convert to black and white` switch row (tooltip `Reset every
colour to grey setting to its default`), on the `Film profile` row, on
the header line of the `Colour balance — Shadows (dark areas)` card,
on the `Saturation` row, on the `Adaptive contrast — Auto suggestion`
row, on the `Luminance noise` row, on the `Smart Heal` row, on the
`Sharpen preset` row (tooltip `Reset every sharpen setting to its
default`: the amount goes back to 0, `Sharpen radius` to 2.0, `Sharpen
threshold` to 3 and `Brightness only` on, as a new edit starts), and
the existing `Reset` of `White balance`. `Grain reduction` has a single
value, so its reset button does both jobs. A curve has
no default point position, so its `In` / `Out` fields have no reset of
their own: use `Preset` → `Linear` to reset one curve, or the card's
`Reset` for all four. In the same way the `R`, `G` and `B` boxes of
`Negative conversion`'s `Film base`, `Black density` and `White
density` rows have no reset of their own: the tool's `Reset` turns the
conversion off, and `Auto` or the `Film` choice sets them again. On
`Selective colour`, the reset of `Hue shift`, `Saturation` and
`Lightness` acts on the range `Colour range` shows, and the reset of
`Custom hue` puts the custom range back on its own starting hue (30°
for `Custom 1`, 210° for `Custom 2`). The record of the clip Auto used
(`Clip …% — wrote explicit values` on the `Auto` rows of `Negative
conversion` and `Adaptive contrast`) has no number field: Auto writes
it, and editing any value by hand drops it.

**Live adjustment preview.** Moving any Adjustments control updates
the selected exposure's box on the preview about a tenth of a second
after you stop moving it — with NO scan: the live result is drawn as
an overlay inside that exposure's box. The `View:` toolbar buttons —
`After` (the default), `Before` and `Split` (left half without
adjustments, right half with them) — choose what the box shows, and
the `\` key flips Before ↔ After (from Split it goes to Before).
Adjustments still run at scan time in a fixed order — smart heal →
white balance → film profile → levels → curves → grain reduction →
sharpen — each on a NEW image; with none set, no adjusted file is
produced, and with adjustments set the scan writes them to a NEW
`<stem>_exposureNN_adjusted.tiff` — originals are never modified.
Every tool the live preview shows is applied: `Test Scan`, `Scan
Selected Exposures…` (also with `Scan once, split into exposures`) and
the scan jobs queued with `Add to Scan Jobs` all apply the curve and
the per-channel levels too, and each exposure keeps its own tools when
you select another exposure, move or resize its box, or scan. If
a live render fails, the status says `Live preview failed: …` and the
box falls back to the unadjusted preview; scanning itself is
unaffected.

- `Negative conversion` — Lumenosity's own conversion of a scanned
  colour negative into a positive. Its subtitle says what it is: `In-house
  conversion of a colour negative — no film manufacturer data`. It does
  not imitate any film stock or any of the external converters on the
  Convert page. The first time you switch it on it measures the frame
  at once (as `Auto` does), or, with no frame to measure, starts from
  generic values. Switching it off and on again keeps your values, so
  you can compare before and after without losing edits; press `Auto`
  to measure again. The rows below the switch:
  - `Film` (`What was scanned; a slide is not inverted`) — what the
    frame is: `Colour negative`, `Black-and-white negative` or
    `Slide (positive)`. Its tooltip: `Colour and black-and-white
    negatives are inverted, a slide is not. Changing the film sets the
    values below again for it`. Like the other rows, it can be changed
    only while the conversion is on. Changing it measures the frame
    again for that film (as `Auto` does), or, with no frame, sets that
    film's starting values; one undo brings the previous film and
    values back. The switch's subtitle follows the choice:
    - `Colour negative`: `In-house conversion of a colour negative — no
      film manufacturer data` (the conversion described below).
    - `Black-and-white negative`: `In-house conversion of a
      black-and-white negative — no film manufacturer data`. The scan is
      made grey first and converted with one density curve, so the
      result is neutral grey (R = G = B) with no orange-mask handling.
      Each row's three values move together, and `Film base` reads
      `Scanner value of the clear film (base and fog); the three
      channels move together`.
    - `Slide (positive)`: `In-house tone mapping of a slide, not
      inverted — no film manufacturer data`. Nothing is inverted. The
      slide's starting values leave the scan exactly as it is; `Auto`
      sets each channel's black and white point from the slide's
      densest and clearest film (ignoring 0.5% at each end), which
      also takes out an overall colour cast. For a slide the thinner
      density is the white one, so the two density rows swap names:
      the upper row is `White density` and the lower `Black density`.
      `Film base` reads `Scanner value of the clearest film, per
      channel`, and `Output gamma` reads `1 = no midtone change; higher
      brightens the midtones`.

    The conversion starts at the film the scan recorded: a capture made
    with `Film Type` `Positive Film` starts as `Slide (positive)`, one
    made with `Negative Film` (or any file without a record) as `Colour
    negative`. The scanner offers no black-and-white setting, so choose
    `Black-and-white negative` yourself. A scan records its film type in
    the settings saved beside it (`<capture>.densilume.json`), which a
    scan writes when it has adjustments, or when you use `Save Settings
    to Capture`. Saving an edited copy keeps that record.
  - `Auto` (`Measure this frame's film base and density range`) measures
    the clearest film in the frame as the film base (the orange mask)
    and the frame's density range, per channel, and writes the numbers
    into the rows below; afterwards its subtitle reads, for example,
    `Clip 0.5% — wrote explicit values`. Change any value by hand and
    the subtitle reads `Edited by hand — values below are not from
    Auto` instead, and reloading those settings keeps that text.
    Nothing is measured when the file is rendered: the numbers you see
    are what is saved. `Auto` skips a dark border along the frame's
    edges, such as the film holder's edge or the scanner lid's shadow,
    so that it is not counted as the densest film and does not darken
    the picture. From each edge it skips the rows and columns that are
    mostly far denser than anything in the middle of the picture, plus
    a margin of 2% of the frame's short side. A frame without such a
    border is measured whole. A border wider than about a tenth of the
    frame's side is not recognised: draw the box closer to the picture,
    or set the densities by hand. `Auto` ignores only the brightest 0.5% of the
    frame, so if more of it than that is sprocket holes or bare scanner
    bed, it takes that light for the film base: the orange mask is not
    removed and the picture keeps a strong blue-cyan cast. Scan with the
    box inside the film's edges, or set `Film base` by hand.
  - `Film base` (R, G, B, 1–255) — the scanner value of clear film.
  - `Black density` and `White density` (R, G, B) — the film density
    above the base that becomes black and white in the positive.
    Setting them per channel is what removes the orange cast. White
    density always stays a little above black density.
  - `Output gamma` (0.2–5, `1 = linear in density; higher brightens the
    midtones`).

  A black-and-white negative mixes the three channels into one grey
  before converting, so an edited copy that would be saved at 16 or 48
  bits is saved at 8 bits instead, and the save message says so.

  How it works: for each channel, the scanner value is divided by the
  film base, turned into density (`D = −log10 T`, the photographic
  definition of density), and stretched so the black and white densities
  become 0 and 255. It is a straightforward per-channel method, not a
  calibrated film profile — fine-tune the result with `Levels`, `Curves`
  and `Colour balance`, which come after it. On a greyscale file in the
  Edit pane it is greyed out (`This file has one grey channel; colour
  negative conversion needs a colour scan`), whichever `Film` it shows:
  the black-and-white and slide modes also expect a colour scan of the
  film. If pasted, preset or saved settings
  switch it on for a greyscale file, its values stay greyed out but the
  switch still works, so you can switch it off; once off it stays off.
- `Auto tone` (`Sets Levels and Curves below from this image — edit
  them afterwards`), right below `Negative conversion` — the `Auto
  tone` button sets the `Levels` and `Curves` cards automatically in
  one click. (The `Auto` buttons inside `Negative conversion` and
  `Adaptive contrast` are separate: they set only their own tool's
  values.) Its tooltip reads `Set levels and
  curves automatically: per-channel black and white points (0.1 %
  clipped at each end), mid gamma and colour-cast removal. The values
  stay editable in Levels and Curves`. It is not a hidden effect: the
  values it computes land in the cards' own controls, where you can
  check and change them, and one `Auto tone` click is one step for `Undo`
  in the Edit pane. What it does:
  - for each of R, G and B, it sets the black point and white point so
    that 0.1 % of that channel's pixels are clipped at each end (where
    the channels differ, they get their own `Red levels` / `Green
    levels` / `Blue levels`; where all three agree, only the master
    values are set);
  - it sets `Mid gamma` to move the picture's average brightness
    toward mid-grey (128 out of 255), but never by more than 28 levels
    either way, counted from where the black and white points leave
    it. A normal picture, within 28 levels of mid-grey, comes out at
    mid-grey. A dusk or night scene is brightened by 28 levels and
    stays dark — a dusk frame averaging 87 comes out at about 115, not
    128 — and a bright, high-key picture comes down by at most 28
    levels and stays bright. Auto tone cannot tell a dark scene from a
    daylight frame that simply came out dark, so that frame gets the
    same limited lift: finish it with `Mid gamma` in the `Levels`
    card. The shared mid gamma also stays within 0.5 to 2.0, so some
    pictures move less than 28 levels: one that is almost all pure
    black or pure white, and also an ordinary bright frame — a snow
    frame averaging about 222 once the black and white points are set
    came down 26 levels, with `Mid gamma` at 0.5. No picture moves
    more than 28 levels.
    With `Grey world` each channel's own mid gamma runs
    wider (0.1 to 10), because it is what removes the cast, and the
    master `Mid gamma` then shows the middle one of the three, so it
    can read outside 0.5 to 2.0;
  - it removes a colour cast with the method chosen under `Auto cast
    removal`: `Grey world` (the default — the picture's average colour
    becomes neutral, so each channel gets its own mid gamma) or `White
    patch` (the brightest and darkest parts become neutral; one mid
    gamma for all three). The tooltip reads `Used by the next Auto
    tone click. Grey world: the picture's average colour becomes neutral.
    White patch: its brightest and darkest parts become neutral`;
  - `Auto style` picks the `Master` curve it writes: `Neutral` (the
    default — levels only, every curve straight), `Punchy` (a gentle S
    curve for more contrast) or `Soft` (a gentle curve with less
    contrast). Its tooltip reads `Used by the next Auto tone click.
    Neutral: levels only. Punchy: adds a gentle S curve. Soft: adds a
    gentle contrast-reducing curve`. `Auto tone` resets the `Red`,
    `Green` and `Blue` curves to straight lines.

  `Auto tone` measures the image the `Levels` card actually receives: the
  picture after `Negative conversion`, `White balance` and `Film
  profile`, which run before levels (so with the conversion on, it
  measures the positive, not the negative) — and it measures the whole image, not a thumbnail, so the
  saved file clips the same 0.1 % per end the tooltip promises. It
  measures away from the interface thread: while it works the button is
  greyed out and the row reads `Measuring this image…`. If the image or
  its settings change while it measures, that run is dropped and the
  row says `Auto tone was cancelled: the image or its settings changed
  while it measured. Click Auto tone again`. Changing `Auto style` or
  `Auto cast removal` changes nothing until you click `Auto tone`
  again. With no image (no file open, or no exposure with a preview
  selected) the
  button is greyed out and reads `Auto tone needs an image: open a file
  or select an exposure with a preview`. If the image cannot be
  measured, the row says `Auto tone could not measure this image: …`
  and nothing changes. When the picture leaves nothing to change — a
  single colour, or a pure black-and-white image — nothing is written,
  the settings already there are left alone, and the row reads `Auto
  tone found nothing to change in this image`. A channel that holds a
  single level (a perfectly flat colour) is left alone rather than
  stretched. A crop that is blank apart from scanner noise is still
  stretched, though: a grey crop varying by one level either way gets
  a narrow window (black 125, white 131) that spreads its noise across
  most of the tonal range, and a black frame with noise in levels 0
  to 3 is lifted the same way. The live preview shows the result, so
  a stretched blank crop is plain to see before you scan or save. On a
  greyscale file in the Edit pane, `Auto tone` measures the grey values and
  sets the master levels only. The method is a plain statistical one —
  percentiles, an average and a gamma — not a content-aware or learned
  model. In the Preview window, scans apply the per-channel values and
  the curve it writes, as they apply every tool the live preview shows.
- `Restore faded colour` (`Sets Curves and Saturation below from this
  image and Colour balance to neutral — edit them afterwards`), right
  after the `Levels` rows and shown in `Expert` only — for a faded colour print or slide, the
  `Restore faded colour` button sets the `Red`, `Green` and
  `Blue` curves of the `Curves` card and `Saturation` in one click, and
  sets the `Colour balance` sliders to neutral. Its tooltip
  reads `Restore faded colour: stretches each colour channel between
  its own black and white points (0.5 % clipped at each end), straight
  in between, then lifts saturation as much as the picture has faded:
  the more its colours had to be stretched, the bigger the lift. It
  does not even out the channels, so a picture's own colours stay, and
  it sets Colour balance to neutral. The values stay editable in
  Curves, Colour balance and Saturation`. Like `Auto tone`, it is a preset, not a hidden effect: every
  value it computes lands in those cards' own controls, where you can
  check and change it, and one click is one step for `Undo` in the
  Edit pane. Each step measures the picture its own card receives:
  - **Curves.** Faded dyes no longer reach black or white, and each
    fades by its own amount. For each of R, G and B it finds the black
    and white points with 0.5 % of that channel's pixels clipped at
    each end, and draws a curve that takes the black point to 0 and
    the white point to 255. Each curve has up to five points you can
    drag: the black point, a point near each end that keeps the
    stretch straight, the midpoint and the white point. The stretch is
    a straight line between the black and white points: nothing evens
    out the three channels, so a picture with a strong colour of its
    own (a blue sky, a green tree) keeps it instead of getting a cast
    of the opposite colour. Any overall colour cast the fading left is
    for you to judge and remove with `Colour balance`. Your own
    `Master` curve is kept as it is.
  - **Colour balance.** The tool is set to neutral: all nine sliders
    (`Shadows`, `Midtones (middle tones)` and `Highlights`, each for
    red, green and blue) are set to 0 and `Preserve luminosity` is on.
    It replaces whatever was set there, so clicking twice gives the
    same values.
  - **Saturation.** `Saturation` is raised just enough for the most
    saturated tenth of the picture to reach the saturation of a
    normally coloured photograph (an HSV saturation of 0.75), but only
    as far as the picture has faded. How faded it is comes from the
    `Curves` step: how much its colours had to be stretched. If red,
    green and blue already spanned 90 % of the levels or more on
    average, the picture counts as not faded and `Saturation` is not
    raised at all; at 65 % or less it counts as badly faded and may be
    raised by up to 0.5; in between, the most it may be raised grows
    evenly from 0 to 0.5. A picture already that colourful gets 0, and
    so does a black-and-white or nearly neutral one. A picture that
    lost colour but kept its full range of tones — its blacks still
    black and its whites still white — gets little or no lift: raise
    `Saturation` yourself. `Selective colour` and `Convert to black and
    white` run between `Colour balance` and `Saturation`, so this is
    measured after them: a selective-colour boost leaves less to lift,
    and with `Convert to black and white` on `Saturation` is set to 0.
    `Vibrance` is set to 0.

  It replaces the `Red`, `Green` and `Blue` curves, the colour balance
  and the saturation already there. `Levels`, the `Master` curve and
  every other card are left alone, and it measures the picture that
  `Negative conversion`, `Levels` and the other tools before `Curves`
  produce — so `Auto tone` first and then `Restore faded colour` works,
  and clicking `Restore faded colour` twice gives the same values.
  While it measures, both the `Auto tone` and the `Restore faded
  colour` buttons are greyed out and the row reads `Measuring this
  image…`. If the image or its settings change meanwhile, the run is
  dropped and the row says `Restore faded colour was cancelled: the
  image or its settings changed while it measured. Click Restore faded
  colour again`. With no image the button is greyed out and reads `Restore
  faded colour needs an image: open a file or select an exposure with
  a preview`; on a greyscale file in the Edit pane it is greyed out and
  reads `This file has one grey channel, so there is no colour to
  restore`. If the image cannot be measured, the row says `Restore
  faded colour could not measure this image: …` and nothing changes.
  When there is nothing to restore — a single colour, or a pure
  black-and-white image — nothing is written, the settings already
  there are left alone, and the row reads `Restore faded colour found
  nothing to change in this image`. The method is plain statistics —
  percentiles and a saturation percentile — not a
  content-aware or learned model, and it cannot bring back dye that has
  faded away completely. In the Preview window, scans apply the
  curves, colour balance and saturation it writes, as they apply every
  tool the live preview shows.
- `Levels — drag the black / mid / white markers` — a live histogram
  of this exposure's preview crop; the three markers set the black
  point, mid gamma and white point. With `Negative conversion` on, the
  histogram shows the converted picture as this step receives it, not
  the negative: it is counted from the live preview's copy in the
  background, and follows a moment after you change the conversion or
  another setting before this step. It grades pixels — it does not
  recover clipped detail. Above the histogram:
  - `Channel:` picks the histogram view: `RGB` (the three channels
    overlaid, the default), `R`, `G` or `B` (one channel on its own) or
    `Luma` (brightness). With `R`, `G` or `B` chosen, the markers move
    that channel's own levels.
  - `Stacked` shows R, G and B as three stacked rows instead of one
    overlay. It only changes the view.
  - `Show clipping` marks the pixels the live preview clips: red where
    a channel is at 0, blue where a channel is at 255. It only changes
    what the preview shows. Saved files and scans never carry the marks.

  Below the histogram, `Black point` (0–255), `Mid gamma` (0.1–10) and
  `White point` (0–255) set the master values exactly; they apply to
  R, G and B together. Choosing `R`, `G` or `B` under `Channel:` also
  shows that channel's own rows (`Red levels`, `Green levels` or `Blue
  levels`) with a `Use master levels` checkbox. Untick it, or edit those
  rows, to give that channel its own black point, mid gamma and white
  point; tick it again to make the channel follow the master values.
  Levels on one channel leave the other two channels exactly as they
  were. Under the histogram, `Pick Black Point` and `Pick White Point`
  are pipettes. Turn one on, then click the image once. Their tooltips:
  `Click the darkest spot that should be black: its red, green and blue
  become each channel's black point` and `Click the brightest spot that
  should be white: its red, green and blue become each channel's white
  point`. Either way the spot renders as pure black or
  pure white, unless a channel can't get there: each channel's black
  point has to stay below its white point, so a white pick can't lift
  a channel that is at or below its black point (a white pick on a spot
  with a channel at 0 can't make that spot white), and a black pick
  can't darken a channel at or above its white point (a spot with a
  channel at 255 can't be made black). The values appear in the `Red
  levels`, `Green levels` and `Blue levels` rows, where you can change
  them. The pipette reads
  a 5 × 5 pixel average of the image as the levels step sees it, after
  white balance and the film profile. The status line says `Click the
  spot that should be black.` (or `… white.`) while it waits, then
  `Black point set per channel: R … · G … · B ….` (or `White point set
  per channel: …`). Per-channel values are applied in the Edit pane and
  by scans from the Preview window alike. In the Edit pane, a
  greyscale file has one grey channel, so `Channel:` stays on `RGB`,
  the per-channel rows stay hidden, and the tooltip reads `This file
  has one grey channel, so only the master levels apply`. On such a
  file `Pick Black Point` and `Pick White Point` set the master
  `Black point` and `White point` rows instead.
- `Curves — click the curve to add, drag to move, right-click to
  delete` — a gradation curve drawn over a histogram of this
  exposure's preview crop (all three colours behind `Master`, the one
  colour behind each channel). With `Negative conversion` on, it is the
  histogram of the converted picture after `Levels`. `Channel` picks the curve being edited:
  `Master`, `Red`, `Green` or `Blue` (the three colour-channel curves
  apply first, then the `Master` curve). `Preset` offers `Linear` (the
  straight line — no change), `Light S` and `Strong S` (a gentle and a
  strong contrast curve) and applies the choice to the selected
  channel. Click the curve to add a point, drag a point to move it and
  right-click a point to delete it; the two end points never move.
  With a point selected, `In` and `Out` (0–255) set its position
  exactly; a point's `In` value is a whole number and stays at least
  one step from its neighbours. A curve never overshoots: between two
  of its points it only rises or stays level. In the Edit pane, a
  greyscale file has one grey channel, so `Channel` stays on `Master`
  and its tooltip reads `This file has one grey channel, so only the
  Master curve applies`.
- `Selective colour` — change one range of colours and leave the
  others alone. `Colour range` picks the range the rows below edit:
  `Reds`, `Yellows`, `Greens`, `Cyans`, `Blues`, `Magentas`, `Custom 1`
  or `Custom 2`; choosing a range changes nothing by itself. For the
  chosen range:
  - `Hue shift` (`Degrees; positive turns red toward yellow`) turns the
    range's colours around the colour wheel. Its range follows `Range
    width`: about ±34 degrees at the default 60, from about ±6 at 10 to
    about ±103 at 180 (0.9 × 2 × width ÷ π). That stops just short of
    the point where neighbouring colours inside the range would cross
    over each other and a smooth gradient would break into bands.
    Narrowing `Range width` pulls any shift beyond the new limit back to
    it; widening it again does not restore the old value. A shift saved
    past the limit (for example pasted from an older recipe) is shown
    and applied at the limit. Two ranges that overlap still add up:
    pushed toward each other (say `Reds` toward yellow and `Yellows`
    toward red) or stacked on the same colours, they can still make
    colours meet between them. That comes from combining ranges and is
    expected, not a fault.
  - `Saturation` (`Percent; -100 turns the range grey`), −100 to 100:
    −100 turns the range grey at its own brightness, +100 doubles its
    colour (never pushing a channel past black or white).
  - `Lightness` (`Percent; toward white or black`), −100 to 100.
  - `Custom hue` (`Centre of the custom range, in degrees`), 0–359,
    shows only for `Custom 1` and `Custom 2`: the hue the custom range
    is centred on (0 red, 60 yellow, 120 green, 180 cyan, 240 blue,
    300 magenta). They start at 30 (orange, for skin tones) and 210
    (sky blue). Instead of typing degrees you can take the hue from the
    picture: turn on `Pick Hue` on that row (`Click a colour in the
    image to centre this custom range on it`) and click the colour once.
    The status line says `Click a colour in the image to centre Custom 1
    on it.` while it waits and `Custom 1 is now centred on hue N°.`
    afterwards. The hue is the colour's as `Selective colour` receives
    it, after the tools that run before it such as `White balance`,
    `Film profile` and `Levels`, so on a finished picture it can differ
    from the colour you see. It is an average over 5 × 5 pixels of the
    reduced picture the live preview works on, also while you look at
    the full-size view, so a single grain does not decide it. A grey spot has
    no hue: the range keeps the one it has, and the status line says
    `That spot is grey, so it has no hue to pick. Custom 1 stays at
    N°.` The pick is one undo step in the Edit pane, even while the
    range changes no colour yet. A range with a hue but its sliders at 0
    is no adjustment: a scan writes no adjusted file for it. Choosing
    another range, switching to Beginner or opening a file with one grey
    channel ends a pick that is still waiting.

  `Range width` (`Degrees each range reaches from its centre`), 10–180,
  default 60, is shared by every range: a range's effect fades out
  smoothly from its centre and stops completely at that many degrees
  away. At 60, `Reds` fades out exactly where `Yellows` and `Magentas`
  are centred, so it never touches blues, and neighbouring ranges blend
  into each other without a seam. The effect also scales with how
  colourful a pixel is: neutral greys, whites and blacks are never
  changed, and nearly grey pixels change only a little.

  `Show affected area` (`View only — saved files never carry it`)
  shows the chosen range's reach on the live preview, as grey levels:
  white where a pixel gets the range's full effect, black where it is
  untouched. It is measured on the picture as it reaches this step,
  after the adjustments that run before it (`Smart Heal`, `White
  balance`, `Film profile`, `Levels` and `Curves`). It
  only changes what the preview shows; saved files and scans never
  carry it, and while it is on it replaces the `Show clipping` marks.
  Like those marks it is drawn over the live preview, which appears
  once any adjustment is set. In the Edit pane a greyscale file has no
  colour to select, so the rows are greyed out and the `Colour range`
  tooltip reads `This file has one grey channel, so there is no colour
  to select`. The custom hue is set with `Custom hue`; this build has
  no pick-from-image for it.
- `Convert to black and white` (`Colour to grey: choose how bright
  each colour turns`) — a switch that turns the picture into black and
  white, with control over how light or dark each colour comes out.
  Off (the default), the picture keeps its colour. On, every pixel
  becomes one grey value: its ordinary brightness (the same weighting
  as a standard greyscale conversion, to within one level), made
  lighter or darker by the rows below according to how much of each
  colour the pixel holds. While the switch is off the other rows are
  greyed out; the switch alone decides whether the picture turns grey,
  so it is grey even with every row at 0.
  - `Filter preset` (`Inspired by coloured filters on black-and-white
    film, not manufacturer data`) sets all six colour rows at once.
    A coloured filter on black-and-white film passes its own colour,
    which prints lighter, and holds back the opposite colour, which
    prints darker; the presets imitate that behaviour. They are not
    measured from any manufacturer's filter:

    | Preset          | Reds | Yellows | Greens | Cyans | Blues | Magentas |
    |-----------------|-----:|--------:|-------:|------:|------:|---------:|
    | `Neutral`       |    0 |       0 |      0 |     0 |     0 |        0 |
    | `Red filter`    |   60 |      30 |    −30 |   −50 |   −60 |       20 |
    | `Yellow filter` |   20 |      30 |     10 |   −10 |   −30 |      −10 |
    | `Green filter`  |  −30 |      10 |     40 |    10 |   −20 |      −40 |
    | `Orange filter` |   40 |      30 |    −10 |   −30 |   −50 |       10 |

    `Neutral` is the ordinary greyscale conversion. `Yellow filter`,
    `Orange filter` and `Red filter` darken a blue sky progressively
    more; `Green filter` lightens foliage and darkens reds and skin
    tones. Once you change a row the preset shows `Custom`; choosing
    `Custom` changes nothing by itself.
  - `Reds`, `Yellows`, `Greens`, `Cyans`, `Blues` and `Magentas`
    (`Percent; lighter or darker in grey`), −100 to 100: how much
    lighter (positive) or darker (negative) that colour turns in the
    grey picture. +100 lifts a fully saturated colour up to the
    brightness of its own strongest channel: a pure, full-strength
    colour goes all the way to white, while a darker shade of it stays
    darker, so the shading inside a coloured area survives (with `Red
    filter`, a dark red and a bright red still come out clearly
    different greys). −100 darkens a colour toward the brightness of
    its own weakest channel, never past it: a pure, full-strength
    colour goes all the way to black, while a pale colour, which holds
    plenty of every channel, stays fairly light (with `Red filter`, a
    pale hazy sky comes out only slightly darker than with `Neutral`,
    while a deep blue sky still turns clearly darker).
    The colours are the same six ranges as
    `Selective colour` at its default `Range width` of 60 degrees, so
    `Reds` reaches orange but not yellow, and neighbouring colours blend
    without a seam. Neutral greys, whites and blacks never change, and
    nearly grey pixels change only a little.
  - `Grey output` picks how the grey picture is stored: `RGB (three
    equal channels)` (the default) or `Greyscale (one channel)`, a
    smaller single-channel file. A scan's 48- or 64-bit output is
    still RGB or RGBA, as its `Output Bit Depth` name says, with three
    equal channels; for a single-channel deep file, choose `16-bit
    grayscale`.

  It runs after `Selective colour`, so a colour you change there feeds
  the grey mix. In the Edit pane a greyscale file is already black and
  white, so every row is greyed out and the switch's tooltip reads
  `This file has one grey channel: it is already black and white`.
- `Saved profiles` (`Your own negative conversions and film looks, as
  files you can share`), in Expert mode — use, save and share your own
  film profiles. See [Saved profiles](#saved-profiles).
- `Film profile` — one of nine looks (`None`, Portra 400, Portra
  800, Ektar 100, Gold 200, UltraMax 400, HP5 Plus, Tri-X 400, Delta
  400, Kodachrome), followed by the looks you saved or imported yourself. The honest limit is the row's subtitle: `Inspired by stock
  characteristics — not manufacturer data` — creative looks named
  after stocks, not measured manufacturer curves. For a look of your own
  it is `A photographer's own look — not manufacturer data`. In Expert mode,
  `Profile strength` (`1.00 = the full look; lower blends it out`,
  0–1) sets how much of the look applies; it can be changed once a
  profile is chosen. The row is in the Edit pane only. A look saved at
  partial strength (in a settings file or a preset) keeps that
  strength in the Edit pane when you open and save the file, but any
  look you pick from the list, including a different one, starts at
  full strength. `Undo` brings the saved look back at its own strength.
  The Preview window applies a look at full strength only, so it does
  not offer `Profile strength`, and a partial-strength look pasted
  there is shown at full strength.

  Kodachrome is a starting point for scans of Kodachrome slides. It
  takes out the blue cast they usually scan with and brings greys back
  to neutral; it adds no contrast, saturation or warmth of its own. The
  brightest areas can turn slightly cream. Above a light grey of about
  230 (of 255), the scan's blue is already at its maximum, so too little
  of it is left to balance: snow, white shirts and slide frames show it,
  and pure white comes out as 255/255/228. Its
  values were set by hand, not measured from real slides, and the cast
  differs from scanner to scanner. Its profile file says so in its note:
  "inspired by stock characteristics — not manufacturer data. A
  calibration target is the measured route." A measured correction
  needs a calibration target made for Kodachrome (an IT8 target);
  building a profile from one is not in Lumenosity yet. On a slide film
  without that cast, or on a converted negative, it turns the picture
  warm: lower `Profile strength` or choose `None`. Lumenosity never
  applies it on its own.
- `Colour balance` — three cards, `Colour balance — Shadows (dark
  areas)`, `Colour balance — Midtones (middle tones)` and `Colour
  balance — Highlights (bright areas)`, each with three sliders from
  −100 to 100: `Cyan–Red`, `Magenta–Green` and `Yellow–Blue` (each
  slider's tooltip reads, for example, `Shadows Cyan–Red offset, -100
  to 100 (0 = unchanged)`). A slider pushes its tonal range toward the
  named colour; 0 leaves it alone. The ranges overlap smoothly by
  brightness: a shadow shift is strongest in black and fades to nothing
  at white, and a highlight shift the other way round, so correcting
  the shadows never tints the brightest highlights. `Preserve
  luminosity` (on by default; subtitle `Keep each range's brightness
  while its colour shifts`, tooltip `Hold the picture's luminance while
  the colour offsets apply`) keeps each pixel's brightness while its
  colour moves, so pure black and pure white stay exactly as they are,
  each slider keeps its own hue (a Cyan–Red push only reddens or cools,
  it adds no magenta or green), and an equal push on all three sliders
  of a range, which would only brighten or darken, changes nothing;
  turn it off and a shift also lightens or darkens its range, and
  tints black and white too.
- `Saturation` (`-1 to 1 — negative mutes every colour, 0 is off`;
  tooltip `Colour saturation, -1 to 1 (0 = unchanged)`) — scales every
  colour's saturation: −1 makes the picture fully grey at the same
  brightness (a deep blue sky becomes a dark grey, not white), +1
  doubles the saturation where no channel would clip. `Vibrance` (`0 to 1 — boosts muted colours, saturated
  ones stay`; tooltip `Vibrance boost, 0 to 1 (weight 1 − S per
  pixel)`) boosts muted colours more than already-strong ones: a
  pixel's boost is weighted by `1 − S`, where S is its saturation, so
  a fully saturated colour gets none. Both keep each pixel's
  brightness and hue, and neutral greys stay exactly grey.
  On a greyscale file in the Edit pane, the colour-balance and
  saturation controls are greyed out — a grey file has no colour for
  them to change — and their tooltip reads `This file has one grey
  channel, so colour balance has no effect` or `This file has one grey
  channel, so saturation has no effect`.
- `Adaptive contrast` — opens up dark areas and holds back bright ones,
  judged by their surroundings, plus optional local contrast:
  - `Adaptive contrast — Auto suggestion` with its `Auto` button
    (subtitle `From the preview's luma percentiles — writes explicit
    values`) measures the preview and writes ordinary numbers into the
    rows below; afterwards the subtitle reads, for example, `Clip 0.5% —
    wrote explicit values`. Editing any value afterwards clears that
    record — the numbers are yours then, and the subtitle returns to
    `From the preview's luma percentiles — writes explicit values`.
    With `Negative conversion` on, `Auto` measures the converted picture
    with every setting that comes before this step, at full resolution:
    the row says `Measuring this image…` until the values are in. If you
    change something meanwhile, nothing is written and the row says
    `Auto contrast was cancelled: the image or its settings changed while
    it measured. Click Auto again`; a picture it cannot measure gives
    `Auto contrast could not measure this image: …`.
    `Auto` writes `Mask size` only while it is still at its default 5:
    a size you chose by hand is left as it is. Nothing is analysed when
    the file is rendered: the numbers you see are what is saved.
  - `Shadow lift` (`Raise dark areas (0 = off)`, 0–1) brightens dark
    pixels that sit in a dark neighbourhood; `Highlight compression`
    (`Hold back bright areas (0 = off)`, 0–1) darkens bright pixels in a
    bright neighbourhood. Midtones are left alone and every channel moves
    by the same amount (greys stay grey). That amount is capped so no
    channel is pushed to pure white or pure black that was not there
    already: even a saturated colour gains no clipped channel.
  - `Mask size` (`How far the brightness mask reaches, % of the long
    edge`, 0.5–25, default 5) sets how large a "neighbourhood" is. It
    is a share of the picture, not a number of pixels, so the live
    preview shows the same look as the full-size saved file.
  - `Local contrast` (`Local-contrast strength (0 = off)`, 0–1) adds
    local contrast. While it is above 0 a note says which method runs:
    `Local contrast runs as CLAHE in the filmscan venv.` (contrast-
    limited adaptive histogram equalisation on the lightness channel,
    run by the optional filmscan helper environment) or, when that
    helper is not installed or fails, `Local contrast: PIL fallback —
    CLAHE in the filmscan venv did not run.` — a simpler built-in
    sharpening-style approximation that brightens and darkens fine
    detail on brightness only (one change for all three colour
    channels), so it does not shift hues. It eases off smoothly as a
    pixel nears pure black or pure white, so it hardly pushes anything
    into clipping. It is not the same method as CLAHE and is weaker at
    the same setting. The two methods look different; both keep grey
    pixels grey, so a black-and-white picture stays neutral. Before the
    first preview the note says what the app found when it started: can
    the helper run CLAHE (this needs OpenCV installed in it)? If that
    check has not finished, the note is `Checking how local contrast
    will run…`. After each preview it names the method that preview
    really used. A saved file — an Edit
    pane save, or the `_adjusted` file a scan writes — records the
    method in its TIFF description (`engines
    adaptive_contrast=cv2-clahe` or `…=pil-usm`), and a raw archive
    records it in its fingerprint.
- `Sharpen` (`Unsharp-mask amount (0 = off)`; tooltip `Sharpening
  amount, 0 to 10`) — classic unsharp-mask sharpening, 0–10.
  Over-sharpening creates halos. Below it:
  - `Sharpen preset` (`Sets the amount, radius, threshold and
    brightness-only`) — `Custom`, `Scan default` (amount 0.8, radius
    1.0, threshold 3: light sharpening for the scan itself) or `Print`
    (1.5, 2.0, 2: stronger, for printing), both brightness-only. Its
    tooltip reads `Scan default: light sharpening for the scan itself.
    Print: stronger, for printing`. Choosing one sets the rows below;
    changing a row afterwards shows `Custom`. There is no preset for
    a smaller copy for the web yet: that sharpening only shows once
    the picture has been made smaller, and Lumenosity sharpens the
    full-size scan.
  - `Sharpen radius` (`Edge width in pixels of the full-resolution
    file`, 0.1–100, default 2.0; tooltip `How wide the sharpened edges
    are, 0.1 to 100 pixels`).
  - `Sharpen threshold` (`Smallest contrast that gets sharpened (0 =
    all)`, 0–255, default 3; tooltip `Edges with less contrast than
    this, 0 to 255, are left alone`). A higher threshold leaves film
    grain and fine noise alone.
  - `Brightness only` (`Sharpens brightness and leaves colour alone,
    so edges get no colour fringes`; tooltip `On: sharpen brightness
    only. Off: sharpen red, green and blue separately`). It sharpens
    the picture's brightness and adds the same change to red, green
    and blue, so colours stay as they were. The one exception: where
    a strong setting pushes a light, saturated colour (or a dark one)
    past white (or black), the clipped pixels shift colour slightly.
    In the Edit pane and the Preview window a new edit starts with it
    on; settings saved before this version open with it off, so they
    look exactly as they did.

  The radius, threshold and brightness-only rows grey out while the
  amount is 0. With sharpening on, a note reads `Judge sharpening at
  pixel size: the fitted view shows a reduced copy, where the same
  radius looks wider.`
- `Grain reduction` (`Median-filter strength (0 = off)`) — median
  filter, 0–7. It softens fine detail along with the grain.
- `Noise reduction` — grain and noise reduction that keeps edges
  sharp. Three rows, 0–100 in steps of 5: `Luminance noise`
  (`Brightness grain and noise (0 = off)`), `Colour noise` (`Colour
  speckle and blotches (0 = off)`) and `Noise reduction detail` (`How
  much edge detail to keep`, default 50; it greys out while both
  strengths are 0). With either strength above 0, a note under the
  rows reads `Keeps edges sharp when the filmscan venv can run it;
  otherwise the median filter runs instead and softens fine detail.`
  It runs as non-local means, an edge-preserving filter from OpenCV,
  in the filmscan venv (`~/.venvs/filmscan`), never inside the app
  itself. The app checks once at start-up whether that works (the
  `Noise reduction` line on the loading screen). If it does not — no
  venv, or OpenCV there cannot run the filter — or a run fails, the
  same `Grain reduction` median filter runs instead, at a strength
  set by the larger of the two noise settings, and the detail setting
  has no effect. A run that fails or does not finish in time falls
  back for that preview or save only. Before the first preview the
  note is the general one above; after each preview it names the
  method that preview really used: `Noise reduction runs as
  edge-preserving non-local means in the filmscan venv.` or `Noise
  reduction: median-filter fallback — non-local means in the filmscan
  venv did not run.` The loading screen's `Noise reduction` line says
  why the fallback runs (`the filmscan venv is not installed` or
  `OpenCV denoising could not run in the filmscan venv`). A save that
  ran the fallback still happens and says so with the same fallback
  sentence. A saved file — an Edit pane save, or the `_adjusted` file a
  scan writes — records the method in its TIFF description
  (`engines noise_reduction=cv2-nlmeans` or `…=pil-median`), and a raw
  archive records it in its fingerprint. It runs after grain reduction
  and before sharpening. It is not AI.
- `Smart Heal` — software dust & scratch detection and repair, with
  `Heal sensitivity` (0–100). Honest limit: it is software defect
  removal only — the V550 exposes no infrared channel, so this is
  **not Digital ICE** and involves no AI; defects are found by
  contrast against their surroundings and repaired **pixel by pixel**
  (content-aware inpainting — only the defective pixels are ever
  replaced, so surrounding texture is never smeared into flat
  patches). The default sensitivity is calibrated for real film;
  dense texture is skipped instead of peppered with edits.
  Restoration-grade scratch reconstruction and masks are future work
  (backlog REST-006). While the switch is on, the row shows the note
  `Approximate preview; the final render runs at full resolution.`:
  the live preview runs on a downscaled crop of the exposure's box,
  so the defects the preview finds can differ slightly from the
  full-resolution scan — the scan itself always renders at full
  resolution.
- `White balance` — the gains stored by `Use as white balance` or set
  from up to four neutral points; `Reset` removes them along with the
  points. `Add Point` is a pipette (`Click a neutral grey in the image
  to add a neutral point (up to 4). Drag a marker to move it`). Turn it
  on and click something that should be grey: a numbered marker appears
  on the image and a `Neutral point N` row (`RGB r · g · b at x% ·
  y%`) appears under `White balance`. Each row has a remove button
  (`Remove neutral point N`). Drag a marker to move its point. A press
  on a marker that moves the pointer 4 screen pixels or less is a
  click, not a drag: the marker stays where it is, and with a pipette
  waiting the click picks that spot. Every
  add, move or removal recomputes the gains at once, as a single change
  (one undo step in the Edit pane). With one point the gains are
  exactly what `Use as white balance` gives for that colour. With two
  to four points they are the least-squares best fit that brings all of
  them as close to neutral grey as one set of R, G and B gains can, so
  greys at different brightnesses can be balanced together. Removing
  the last point removes the white balance. With four points the button
  is greyed out (`Four neutral points is the most — remove one to add
  another`). Each point is a 5 × 5 pixel average of the image as the
  white-balance step sees it, after Smart Heal, retouching and
  `Negative conversion`. The
  status line says `Click a neutral grey in the image to add neutral
  point N.` while it waits, `Click inside the image — the pipette is
  still waiting.` after a click outside the image, and then `Neutral
  point N added — white-balance gains R … · G … · B ….` (or `Neutral
  point N moved — …`). With no file open or no exposure selected it
  says `Open an image or select an exposure before using a pipette.`;
  a pick that cannot be used reports `Could not use that pick: …`.
  A pick (or a marker drag, or `Use as white balance`) is read in the
  background whenever a step that runs before the picked one is on,
  such as Smart Heal, retouching or `Negative conversion`, or the white
  balance for a black or white point or for `Pick Hue`. The picture (in
  the `Edit` pane the full-size file) is first worked out up to the
  picked step, and the window keeps responding while that runs: the
  status line says `Reading the picked spot…` until the result is
  applied. The next pick for the same step, while the steps before it
  stay the same, reuses that work and is read at once. A click with
  a pipette waiting while that runs is not used and the pipette keeps
  waiting (`Still reading the last pick — click again when it is
  done.`); a marker dragged meanwhile goes back to its point. If the
  file or a step before the picked one changes while the pick is read
  (another file or exposure selected, Smart Heal changed, or an undo
  that changes such a step), the pick is not
  used: `The picture changed before the pick was read, so it was not
  used — pick again.` A pick that comes back when four neutral points
  already exist says `Could not use that pick: Four neutral points is
  the most — remove one to add another`. The values are the same as a
  pick read at once.
  Copying or saving the white balance as a preset carries the gains
  but not the markers, which belong to one image.
  In Expert mode, `Gain (red)`, `Gain (green)` and `Gain (blue)`
  (subtitle `White balance · 0 to 255`) show the three gains as
  numbers; typing one sets the white balance even without a pick (the
  other two stay at 1.00). Typing a gain removes the neutral points,
  as `Use as white balance` does. Typing or resetting the three gains
  back to 1.00 turns the white balance off, as `Reset` does: at 1.00 /
  1.00 / 1.00 it changes nothing. The arrows step 0.01 — one press
  fine-tunes the gain instead of jumping by 1.00.

**Curves and per-channel levels in scans.** A curve and per-channel
levels (`Red levels`, `Green levels`, `Blue levels`) drawn in the
Preview window belong to the selected exposure, like its other
settings: `Test Scan`, `Scan Selected Exposures…` and `Add to Scan
Jobs` apply them, and the scan's settings file beside the capture
records them, so the `Edit` pane opens the scan with them. The same
applies to `Pick Black Point` and `Pick White Point`, which set
per-channel values. Neutral points and their gains stay with the
exposure and are applied to its scans as well. An exposure
that uses only the other tools is scanned exactly as before. If you
reset a curve or tick `Use master levels` again after scanning, `Save
Settings to Capture` saves it reset: it never brings a tool back from
the settings saved by the scan.

**Sharpening in scans.** All of the Preview window's sharpening
belongs to the selected exposure: the amount, `Sharpen radius`,
`Sharpen threshold` and `Brightness only`, however they were set (a
`Sharpen preset`, the rows, a paste or `Load Settings from
Capture…`). `Test Scan`, `Scan Selected Exposures…` and `Add to Scan
Jobs` apply them, and the scan's settings file records them, so the
scan matches what the `Edit` pane renders from its capture with the
same settings. New sharpening in this window starts with `Brightness
only` on, as in the Edit pane. An exposure that sets only the amount
(for example from settings saved before this version) is scanned
exactly as before, at radius 2.0 and threshold 3 on every channel. The
radius is counted in pixels of the scanned file, and the live preview
is made from the lower-resolution preview scan, so there the same
radius looks wider than it will in the scan.

**Test Scan vs Scan Selected Exposures….** `Test Scan` scans ONLY the
selected exposure's box at the Scan page's current resolution, source
and settings, applies that exposure's software adjustments, and shows
the result in a small window listing the settings used and the note
`Originals are never modified — this test file is a disposable copy
in ~/.cache/densilume/.` The result (`scan_test.tiff`) and
its raw capture live in that cache folder and are disposable.
`Scan Selected Exposures…` scans every ticked exposure to its own
file (the status narrates `Scanning exposure 2 of 4…`); one
exposure's failure never aborts the rest. With nothing ticked it
explains `No exposures selected — tick at least one exposure (or draw
boxes by hand) before scanning.` Only one scan uses the scanner at a
time: while the Jobs drawer's `Scan Jobs` is scanning, `Test Scan`
starts nothing and the status reads `The scanner is busy with another
scan`, and `Scan Selected Exposures…` and `Scan & Archive` (with
`Scan once, split into exposures` on or off) scan nothing and report
every ticked exposure as failed with that sentence, as in `No
exposures were scanned; 3 of 3 exposure(s) failed — exposure 1: The
scanner is busy with another scan`. A failed test scan raises a banner
at the top of the window, `Test scan failed: <reason>`, and so does a
session in which an exposure failed; both add `If the scanner stopped
answering, power-cycle it and wait for a solid green light; then scan
again.`

**Scan once, split into exposures.** The `Scan once, split into
exposures` checkbox (off by default, above the scan buttons) governs
BOTH `Scan Selected Exposures…` and `Scan & Archive`: instead of one
scanner pass per exposure, the session makes **one capture** over the
area covering all ticked exposures, at the Scan page's resolution and
settings, then crops each exposure out of it into its normal output
file. Fewer scanner passes for the same files. Its tooltip states the
trade-off honestly: `One capture over the area covering all ticked
exposures, then cropped per exposure. Scanner brightness/contrast and
multi-pass are not applied in this mode.` While the option is ticked
the per-exposure `Brightness`, `Contrast`, `Multi-pass capture` and
`Noise reduction by averaging` controls grey out and say why
(`brightness and contrast are scanner capture settings, and one
capture covers every ticked exposure`; `multi-pass needs several
captures of the same exposure`; `multi-sampling needs several
captures, and one capture cannot be multi-sampled`) — one capture
cannot vary scanner settings per exposure, and multi-pass and
multi-sampling need several captures. The software adjustments
(levels, film profile, white balance, Smart Heal, grain reduction,
sharpen) are **post**-capture steps and still run per exposure,
exactly as always.
The shared capture is kept as a real file next to the outputs —
`<stem>_exposure01_splitsource.tiff`, or `<name>_001_splitsource.tiff`
with a batch name — because it is the original the crops were cut
from: it is never modified (the crops are NEW files), and it is not
converted or archived by `Scan & Archive` (only the crops are). The
status says `one capture was split into N files — scanner
brightness/contrast and multi-pass were not applied`. Stop is honest
here too: pressed **before** the capture starts it ends the session
with nothing scanned (`stopped before the capture started — nothing
was scanned`); pressed **during** the capture, the capture finishes
and every crop is still produced from it (crops are free), and the
status says `the capture completed and was split into N files`.

**Crop geometry and the scanner's own rounding.** Each crop is placed
by exact millimetre arithmetic (`mm × dpi / 25.4`, offset by the
capture's origin) and is pixel-exact against the kept capture. What
the *scanner* delivers can be slightly smaller than the area it was
asked for: on this V550/epkowa path the captured width is rounded down
to the backend's 16-pixel alignment unit and the height is rounded
down (measured 2026-11-30: a 36 × 24 mm box at 400 dpi delivers
560 × 377 px where the arithmetic says 567 × 378). The same rounding
shrinks scans made one-exposure-at-a-time — it is a property of the
scanner driver, not of this mode. The consequence here: a crop at the
far edge of the shared capture can lose up to 16 pixels (≈ 1 mm at
400 dpi) of its right/bottom edge to the truncation, and the file is
simply that much smaller — everything inside it is still exactly its
own region of the capture.

**Scan & Archive.** `Scan & Archive` does three things in one action,
in order: it scans every ticked exposure exactly like `Scan Selected
Exposures…`; if `Convert with:` names a converter (anything but
`None` — the list is the converter adapters the app knows) it then
runs that converter on each finished scan, results into a
`converted/` folder inside the batch folder, where each scan gets its
own converter folder named the way `Convert` names them:
`converted/minilab/` for the first scan, then `converted/minilab-2/`,
`converted/minilab-3/` and so on (later sessions into the same batch
folder carry on numbering), so a converter that always writes the same
file name — minilab's `minilab.tif`, Negative Vibes'
`negative_vibes.<ext>` — never overwrites an earlier scan's positive;
and it archives each scan — together with its own converted positive
when one exists — into its own `archive/<name>/` folder, with the
usual checksum-verified copy and `export_manifest.json` (one folder
per scan, so repeated runs never overwrite each other). The `Convert
with:` tooltip reads `Engine for Scan & Archive: "None" archives the
scans as captured; a chosen converter runs on each finished scan
(results in converted/, one folder per scan) and its positive is
archived alongside the scan`. Without a chosen engine the archive
holds the original scan only, and the manifest honestly records no
positive (`"positive_path": null`) — no positive copy is fabricated.
A converter or archive failure never loses the scans: they stay on
disk and the failure is reported in the status like any other
per-exposure error. Like every other archive, the originals are only
ever copied, never modified. `Scan & Archive` converts and archives;
it does not tag, rename, or clean up your scans.

**Scan jobs.** `Add to Scan Jobs` queues every ticked exposure as one
scan job for the job manager — nothing is scanned now. Its tooltip
says exactly that (`Queue every ticked exposure as one scan job for
the job manager — nothing is scanned now`) and its screen-reader
label is `Add to Scan Jobs`; the button is enabled only while at
least one exposure is ticked. Queuing takes a SNAPSHOT: the boxes
and settings are copied into the job, so later edits here never
change what was queued. The confirmation is the toast `Added
"{name}" to Scan Jobs`, and the jobs run later in the Jobs drawer's
`Scan Jobs` mode (see [Queued scan jobs (the job
manager)](#queued-scan-jobs-the-job-manager)). Nothing is scanned at
queue time, and the original scans are never modified.

**Output file naming.** Each exposure lands in the folder of your
chosen scan output (`Save to…` on the Scan page), one file per
exposure — `<stem>_exposure01.tiff`, `<stem>_exposure02.tiff`, … —
merged into that single file when multi-pass or multi-sampling is on
(the pass files `<stem>_exposure01_p1.tiff` / `_p2.tiff` are kept;
multi-sampling keeps `_p1.tiff` … `_pN.tiff`). Software
adjustments are written to a NEW `<stem>_exposureNN_adjusted.tiff`
which then feeds the rest of the pipeline; the captures are never
modified. With `Output Bit Depth` deeper than 8-bit, the deep file
takes the exposure's name and the 8-bit capture is preserved as
`<stem>_exposure01_capture8.tiff`. With a `Batch name` set, naming
switches to the batch scheme (see [Named batches](#named-batches)):
everything lands in the `<name>/` folder as `<name>_001.tiff`,
`<name>_002.tiff`, … with the same suffixes on the same index. A
scan never overwrites an earlier one: scanning the next strip into
the same folder and name carries on from the first free number
(`<stem>_exposure03.tiff`, … after `01` and `02`), and a named batch
carries on after the highest `<name>_NNN` already in its folder,
the same rule Scan Jobs follows. On a drive that ignores letter case,
names that differ only in case count as the same name: scanning `roll`
beside `Roll_exposure01.tiff` takes `roll_exposure02.tiff`, and batch
`gig` beside `Gig_001.tiff` carries on at `gig_002.tiff`. The
completion status summarizes
the run (`1 exposure scanned to …` or `N exposures scanned to …`, the
settings used per exposure, `multi-pass exposures were
brightness-shifted, auto-aligned and merged in software (pass files
kept)` when multi-pass ran, and `noise reduction: averaged 4 passes`
when multi-sampling ran). Results route by count: **one** result
is handed to Develop's Convert view exactly like a completed `Start Scan`;
**several** results load onto the Queue pane (the Jobs drawer) for
batch processing — the right home for a batch of exposures. The main
window stays on **Capture** and the Jobs drawer stays closed; a toast
says `Added {count} scans to Jobs` with the number filled in (for
example, `Added 3 scans to Jobs`).

**Stop is honest.** `Stop` (or `Escape`) ends the session after the
exposure in progress, all its passes included when it is multi-pass or
noise reduction: `Stopping — the scan in progress will finish,
then the session ends.`, closing with `stopped early — the scan in
progress was allowed to finish`. While a preview or exposure session
runs, the scan buttons on both windows stay disabled and each side
refuses politely (`The preview window is scanning — stop it first.`)
— one scanner, one session at a time.

**What this software does NOT do.** No Digital ICE: the V550 exposes
no infrared channel through this driver path (probed 2026-11-29), so
hardware dust removal is impossible here — `Smart Heal` is software
defect detection + repair on pixels only, with no AI involved. No
hardware multi-exposure (multi-pass is software-aligned, software-
merged) and no hardware noise filter (multi-sampling averages N
identical passes in software), no manufacturer film data (profiles
are "inspired by stock characteristics"), and no >8-bit capture
(deeper outputs are upconversions). And nothing here ever modifies
your originals: every adjustment produces new files.

#### Saved settings (recipes)

Every exposure's software adjustments can be saved and restored
(GitHub #74). When an exposure **with adjustments** is scanned, the
settings are written to a recipe sidecar beside the capture:
`<capture>.densilume.json` (for example
`roll_exposure01.tiff.densilume.json`). It is always a **new file** —
the capture itself is never modified. The sidecar records the
adjustment steps and their values as plain JSON, and the
`_adjusted.tiff` file's ImageDescription names the recipe's SHA-256
hash so an output can be matched to its settings later. A sidecar is
also rewritten when a file of the same name already carries one, so it
never describes a previous capture.

The `Saved settings` row in the settings group holds the two buttons:

- `Save Settings to Capture` — writes the selected exposure's current
  settings beside its last capture (the button is greyed out until
  that exposure has been scanned in this session; its subtitle reads
  `Scan this exposure to save its settings` and then
  `Last capture: <name>`). The confirmation is
  `Settings saved beside <name>`. The file holds what the
  `Adjustments` panel shows, curves, per-channel levels and the
  sharpening radius, threshold and `Brightness only` included, and the
  panel's version wins when both hold a tool. A tool this
  window never showed for the exposure is never deleted: when the
  settings already saved beside that capture hold one (for example a
  curve, per-channel levels or Retouch strokes added in the `Edit`
  pane after the scan), it is kept, and the confirmation names it:
  `Settings saved beside <name> — kept from the existing settings: <tools>`.
  A tool the window did show and that you reset or removed there (for
  example a curve, or a channel set back to `Use master levels`) is
  left out of the file, even when the saved settings held it. The
  sharpening radius, threshold and `Brightness only` follow the same
  rule: one saved beside the capture (for example in the `Edit` pane)
  that this window never showed is kept, and the confirmation names it,
  as it names per-channel levels, for example
  `Settings saved beside <name> — kept from the existing settings: sharpen radius, threshold and brightness-only`
  (only the settings kept are named, for example just `sharpen radius`).
  The panel, and the next scan from this window, still use the values
  shown here. One you set back to its default here stays at the
  default. A failure raises the banner
  `Settings could not be saved: <reason>` — the scan files themselves
  are never lost either way (a sidecar failure during a scan is
  reported in the session summary as `settings not saved: <reason>`).
  The saved file keeps the existing settings' output choices (for
  example a bit depth chosen in the `Edit` pane), since this window
  has no output controls. When the settings already beside the capture
  cannot be read by this version (for example they were written by a
  newer version of Lumenosity, or edited by hand), they are **kept**,
  not overwritten — see
  [Settings files this version cannot read](#settings-files-this-version-cannot-read) —
  and the confirmation says so. For settings saved by a newer version
  of Lumenosity it reads
  `— the settings file saved by a newer version of Lumenosity was kept as <file>`;
  for a file that is broken it reads
  `— the settings file this version could not read was kept as <file>`.
- `Load Settings from Capture…` — opens a file chooser for a TIFF
  capture and applies the settings saved beside it to the selected
  exposure. `Settings loaded from <name>` confirms it. Every tool in
  them loads, curves, per-channel levels and the sharpening radius,
  threshold and `Brightness only` included, and scans of the exposure
  apply them. Retouch strokes painted in the `Edit` pane
  belong to the file they were painted on and never travel to another
  one, so they are left out, and the confirmation names them:
  `Settings loaded from <name> — not applied in this window: <tools>`.
  The rest of the settings still load. Neutral-point markers belong to
  one photo, so they come back only from this exposure's own capture;
  another capture's settings bring their white-balance gains without
  the markers. If you moved or resized the exposure box since its
  settings were saved, each marker comes back on the spot of film it
  was picked from, as when you move a box: a marker the box no longer
  covers is left out, the status line says `Removed N neutral point(s)
  now outside the exposure box — white-balance gains unchanged: R … ·
  G … · B ….`, and the white balance is exactly the saved one. Settings
  saved by an earlier version bring the markers back at the same
  places inside the box as before.
  This window applies a film
  profile at full strength only, so a profile saved below full
  strength (for example by a preset in the `Edit` pane) loads at full
  strength, every other setting still loads, and the confirmation says
  so, for example
  `Settings loaded from <name> — film profile Portra 400 loaded at full strength (saved at 50%)`
  (after the `not applied in this window` part when strokes were left
  out too). The settings file itself is not changed: if you then
  `Save Settings to Capture` beside that same capture without
  choosing another film profile, the file keeps its own strength, and
  the confirmation names it:
  `Settings saved beside <name> — kept from the existing settings: film profile strength 50%`.
  Choose another profile, `None`, or paste settings, and the save
  writes the profile at full strength, as the window shows it. A capture with
  no sidecar falls back to defaults with
  `No saved settings for <name> — using defaults`. Settings saved by a
  newer version of Lumenosity give `Saved settings for <name> were saved
  by a newer version of Lumenosity — using defaults`; a broken settings
  file gives `Saved settings for <name> could not be read — using
  defaults`. Nothing crashes and the capture is only ever read.

##### Settings files this version cannot read

A settings file can hold a tool, or a newer version of a tool, that
this version of Lumenosity does not have — for example one saved by a
newer version on another computer — or it may have been edited by
hand. This version cannot read it, so it opens the capture with
default settings.

Lumenosity tells the two cases apart (GitHub #159), so you know whether
to update it or to repair the file:

- **Saved by a newer version.** The file is fine; its only problem is a
  tool, or a version of a tool, this version does not have. The messages
  say `were saved by a newer version of Lumenosity`: updating Lumenosity
  brings the settings back. The Edit pane says `Saved settings for
  <file> were saved by a newer version of Lumenosity — starting from
  defaults`; the Preview window and the Convert pane say `Saved settings
  for <file> were saved by a newer version of Lumenosity — using
  defaults`. The Convert pane's `Saved settings` row reads `Saved by a
  newer version — defaults`, and the Library's status line reads
  `saved settings are from a newer version — defaults`.
- **Unreadable.** Anything else wrong with the file — it is not valid
  JSON, it has the wrong format, or a tool's values are out of range —
  keeps the earlier wording: `Saved settings for <file> could not be
  read — starting from defaults` (`— using defaults` in the Preview
  window and the Convert pane), `Unreadable — defaults` on the Convert
  pane's row and `saved settings unreadable — defaults` in the Library.

A file with a newer tool is called "saved by a newer version" only when
that is the only thing wrong with it; if it also has a broken value, it
is reported as unreadable.

Either way, Lumenosity never throws that file away (GitHub #144): when
a save replaces it (`Save Settings to Capture`, `Save Edited Copy`,
`Apply Preset to All Files…` or a scan), the file is kept, byte for
byte, as `<capture>.densilume.unreadable-<n>.json` beside the capture
(`-1`, or the next free number: an earlier kept file is never
replaced), and the save's confirmation names the kept file: `the settings
file saved by a newer version of Lumenosity was kept as <file>` for the
first case, `the settings file this version could not read was kept as
<file>` for the second. The old
file is only replaced once the new settings have been written; if the
save fails, the old file stays exactly where it was and no kept copy
is left behind. To go back to the old settings, open
the capture in the version that wrote them, or rename the kept file
back to `<capture>.densilume.json`. If the old file cannot be kept
(for example the folder is read-only), nothing is written and the save
reports why. `Apply Preset to All Files…` (in the `Edit` pane and in
the Queue's `Apply Preset` mode) counts the kept files at the end of
its summary: `; {kept} settings file(s) this version could not read
kept`, and `; {kept} settings file(s) saved by a newer version kept`
for files saved by a newer version (each is counted in its own part).

### Scanning limitations

The same honesty as everywhere else in the app:

- **Capture is 8-bit.** 16-bit transfer is a verified limitation of
  this scanner path, not a setting; the owner declined the
  2026-11-29 re-test, so ADR-0006's verdict stands as final. The
  16/48/64-bit `Output Bit Depth` options are upconversions, and
  the UI and the converted files say so. The one exception is a deep
  file averaged from several 8-bit passes (`Noise reduction by
  averaging`), and its description tag says exactly that.
- **No infrared / hardware Digital ICE.** The epkowa option list
  exposes no IR/ICE option (probed 2026-11-29). Hardware ICE is
  unreachable on this path; dust handling stays software-only —
  `Smart Heal` in the preview window (defect detection + repair on
  pixels only, no AI), Negative Vibes, FilmScanKit. Parked as a
  future feature.
- **Auto-detection needs visible gaps.** Detection finds individual
  photos inside strips (degenerate slivers rejected, blank strips
  excluded), but it reads the gaps between frames it can see: adjust
  the strip placement so the gaps are visible, try the `Sensitivity`
  slider (higher finds more, smaller boxes), and consider a higher
  `Preview Quality` — `Ultra (800 dpi)` resolves gaps a 400 dpi
  preview may not. Or skip detection and draw the exposure boxes by
  hand, which is the reliable path.

### Finding scans with the Library pane

The Library pane, Library's `Browse` view, browses a folder of scans: click the "Scan Directory"
row to choose one (default `~/Pictures`; your choice is remembered),
or `Refresh` to rescan it. If the chosen folder is gone or cannot be
read, a banner says so with `Choose another folder below, or connect
the drive it is on and click Refresh.` Every image file (`.tiff`, `.tif`, `.ppm`,
`.jpg`, `.jpeg`, `.png`) appears as a thumbnail card with its name and
size. Double-click a file to send it to Develop's Convert view — exactly as
if you had just scanned it, so Export will treat it as the original.
The status line then reads `Selected: <path> — ` and what is saved
beside the file: `saved settings: <steps>`, `no saved settings`,
`saved settings are from a newer version — defaults` or `saved settings
unreadable — defaults` (see
[Settings files this version cannot read](#settings-files-this-version-cannot-read)).

### When a roll's folder is renamed or moved

The archive (`archive.db`, see [Standard install:
`install.sh`](#standard-install-installsh)) keeps each folder of scans
as one roll, with every frame's stars, colour label and tags. The app
does not show the archive yet: the light table, still to come, is where
you will browse, rate and tag rolls.

The archive knows a roll by its folder. If you rename or move a folder
that is already in the archive, the folder shows up as a **new roll**,
starting with no stars, labels or tags, and the old roll's frames read
as missing once they are checked.

Nothing is lost meanwhile. The old roll and all its ratings, labels and
tags stay in the archive, and the scans themselves are never changed:
the archive only reads them. Moving or renaming the folder back to where
it was brings the old roll back as it was. Re-linking the old roll to
its new folder, so every frame keeps its stars, label and tags, comes to
the app with the light table. So does folding a new roll that was already
made from the renamed or moved folder back into the old roll: you are
left with one roll on the new folder, with the old roll's stars, labels
and tags, and anything you gave only the new roll is kept too.

## Choosing the right converter adapter

*Screenshot: Convert pane with adapters checked — TODO (to be captured on a desktop session)*

The Convert pane lists all five adapters with a checkbox each: the row
title is the description, the subtitle is the adapter name
(`(unavailable)` when the tool is missing — it cannot be checked). The
original scan is only ever **read** by adapters, so run as many as you
like and compare.

Below the input, the `Saved settings` row shows the recipe saved
beside the input capture (its `<capture>.densilume.json` sidecar,
issue #74): `None saved — defaults` when there is none, the saved
steps with a short recipe hash when there is one,
`Saved by a newer version — defaults` (with the toast `Saved settings for
<file> were saved by a newer version of Lumenosity — using defaults`) when
a newer version wrote it, or `Unreadable — defaults` (with a toast) when
the sidecar cannot be read. The settings are **shown, not applied** — adapters always
receive the untouched file. The row behaves the same whether the file
was chosen here, handed over by "Open With", or double-clicked in the
Library (whose status line summarises the saved settings too).

For a strip with several photos, the `Detect frames` row (subtitle
`Split a multi-frame strip scan into individual frames`) finds the
frames, and `Convert Selected Frames` converts the ticked ones, each
into its own folder.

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
`MyScan.tiff` produces `MyScan_converted/negpy/…`. Converting the same
scan again never overwrites earlier results: each later run gets a new
folder, `negpy-2/`, then `negpy-3/`, and so on (the Queue pane does the
same). Each adapter folder also contains `<adapter>_manifest.json`
recording the exact command, tool version, output hashes, stats and
warnings of that one run — read it when something goes wrong.

The checked adapters run **one after another**, in list order. While
they run, the status line counts the converters that have finished,
`2 of 5 converters finished` (with "…" until the end). It says
`Done — 5 of 5 converters finished` only once every adapter has
finished (with `1 failed` added after a comma when one failed), the
same sentence appears as a notification, and Compare then receives
every result. A converter that failed also raises a banner at the top
of the pane — `darktable failed`, or the number and names of several —
followed by `The Results list below says why and what to try; then
convert again.` **Stop is honest:** `Escape` lands between adapters —
the one already running finishes, the rest do not start, and the
status reads
`Stopped — 1 of 5 converters finished. The converter already running finished first.`;
Compare receives the results of the adapters that ran. If the scan's
folder can't be written (a read-only mount, another user's folder),
nothing runs: the banner reads
`Conversion not started — can't create <folder>: <reason>` followed by
`Move the scan to a folder you can write to, or fix that folder's
permissions, then try again.`, and `Convert` stays clickable.
`Convert Selected Frames` reports the same problem as
`Frames not converted — can't create <folder>: <reason>`; while it
runs it counts `1 of 2 frames extracted` and then
`1 of 4 conversions finished`, and ends with
`Done — 4 of 4 conversions finished`. A frame that cannot be cut out
counts as failed conversions, and the banner names it
(`frame_02 could not be cut out of the scan`). If no frame can be cut out of
the scan, the banner reads `No frame could be extracted from the scan`
followed by `The rows under Results say why; check that the scan's
folder can be written, then try again.` An adapter whose own folder
can't be made gets an error row under "Results", and the others still
run. Anything else that stops a run from starting reads
`Conversion not started — <reason>` with `Try again; if it keeps
failing, restart Lumenosity.`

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

The Queue pane is in the Jobs drawer: click `Jobs` in the header, or
press `Ctrl+J`, from any workspace.

Click `Add Files…` to select multiple scans (`.tif`, `.tiff`, `.ppm`,
`.jpg`, `.jpeg`, `.png`), check the adapters (NegPy and darktable are
pre-checked when available), then `Run Queue`. Files process
sequentially, each into its own `<scanname>_converted/<adapter>/`
folder. The status line counts files: `1 of 3 files converted` while
it runs (with "…"), ending with `Done — 3 of 3 files converted` —
counting that run only, never an earlier one. A file counts as
converted once all its converters ran and at least one succeeded; a
file where none succeeded counts as failed (`1 failed`, after a
comma). Each finished file shows a check; a file where no conversion
succeeded (a converter failed, or its folder could not be written)
shows an error icon instead, and the queue carries on with the next
file. A file where only some conversions failed keeps its check, and
its row names them after the path (`— failed: darktable`). When any
conversion failed, a banner at the top of the pane gives the count
(`3 conversions failed`) and `Each file's row names the converters
that failed — check those converters, then run the queue again.`
`Escape` stops the queue between conversions:
`Stopped — 1 of 3 files converted. The conversion already running finished first.`
`Clear Queue` is greyed out until the queue has stopped or finished.
If the queue itself breaks, the banner reads
`The queue failed: <error>` with `Run the queue again; files that
finished keep their results.`, and the files it did not reach go back
to waiting. The same Recovery settings apply. `Clear Queue` empties
the list after asking — `Clear the queue?` with
`3 files leave the list. The files themselves are not touched.` — and
only its `Clear Queue` answer clears; `Cancel` keeps the list. An
empty list has nothing to clear, so nothing is asked.

### The Queue pane's three modes

The `Queue` pane starts with a mode switcher under its title:
`Convert` | `Apply Preset` | `Scan Jobs`. Each button's tooltip is
`Switch to Convert`, `Switch to Apply Preset` or `Switch to Scan
Jobs`; its screen-reader label is the words on the button followed
by "mode", such as "Convert mode". The mode you leave the pane
in is remembered between sessions (in
`~/.config/densilume/settings.json`, like the other choices);
`Convert` is the fallback.

- **`Convert`** is the batch conversion described above, unchanged.
- **`Apply Preset`** saves every TIFF in its list with one preset or
  one whole settings file (below).
- **`Scan Jobs`** runs the scan jobs queued from the Preview window's
  `Add to Scan Jobs` button (below).

`Stop` works in every mode — and so does `Escape`. Both stop the
mode that is working, honestly and between items.

### Apply Preset: one recipe for many files

The `Apply Preset` mode saves every TIFF in its list with the same
settings, without opening the files one by one. The `Preset Files`
group states the contract: `Apply a preset or a settings file to
every TIFF in the list.` `Add Files…` (tooltip `Add scan files to the
preset list`) adds scans to the list and `Clear Queue` (tooltip
`Remove all files from the preset list`) empties it again; an empty
list says `Queue is empty` and `Add scan files to apply the preset
to.` Anything that is not a TIFF is listed with the subtitle `Not a
TIFF — skipped` and is never applied — only `.tif` and `.tiff`
files are.

The `Preset` group picks what to apply, and the two choices mean two
different things:

- The **preset dropdown** (`The preset to apply`) holds your named
  presets. `Apply Preset` (tooltip `Apply the selected preset to
  every TIFF in the list`; screen-reader label `Apply Preset`)
  **merges** the preset's ops into each file's saved settings — it
  adds or replaces, never removes.
- **`Settings File…`** (tooltip `Apply a whole recipe file to every
  TIFF in the list`; screen-reader label `Settings File…`)
  opens the `Choose a settings file` dialog (`Recipe files` filter)
  and applies the picked recipe file as a whole: its ops **replace**
  the file's entire saved set, dropping the ops the file did not
  carry. If the file was saved by a newer version of Lumenosity, the
  banner at the top of the pane says `{file} was saved by a newer
  version of Lumenosity — nothing was applied` (GitHub #304); a file
  that is really broken still shows the reason it could not be read.
  Either way the banner adds `Choose another preset or settings
  file.`, as it does for a preset that cannot be read.

Retouch strokes are the one exception to both: they belong to the
file they were painted on. Each file keeps its own strokes, and the
strokes in a preset or settings file are never applied to any file in
the list. Neutral-point markers belong to one photo in the same way:
a preset or settings file that holds a white balance brings its gains
but not its markers, and since that white balance replaces each
file's own, the file's own markers go with it.

Either way every TIFF is saved as a new edited copy beside the
original — never over it — with its settings sidecar, and one file's
failure is recorded while the rest continue. The status line counts
the work as `2 of 3 files saved` while it runs (with "…"). `Stop`
(tooltip `Stop after the file in progress (it finishes honestly)`;
screen-reader label `Stop applying`) is honest: the file already
running finishes, and the summary wording is pinned — every finished
run reports `Done — 3 of 3 files saved` (with `1 failed` added after
a comma when a file could not be saved), while a run that stops early
reports
`Stopped — 1 of 3 files saved. The file already running finished first.`
instead. A stop must say it stopped. The finished summary ends with
`; {kept} settings file(s) this version could not read kept` when some
files had settings this version could not read, and with
`; {kept} settings file(s) saved by a newer version kept` when some
had settings saved by a newer version (see
[Settings files this version cannot read](#settings-files-this-version-cannot-read));
after a stop the same part follows as its own sentence. A file that
could not be saved raises a banner,
`Preset "<name>" could not be saved to <file>: <reason>`, with
`Check that the files and their folder can be written, then apply the
preset again.` The `Clear Queue` button here asks first, as in
`Convert` mode.

### Queued scan jobs (the job manager)

The `Scan Jobs` mode is the home of the jobs queued in the Preview
window with `Add to Scan Jobs` (see [the preview
window](#the-preview-window-preview)). Nothing is scanned when you
queue — the button's tooltip says `Queue every ticked exposure as one
scan job for the job manager — nothing is scanned now` — and the
toast `Added "{name}" to Scan Jobs` confirms each job.

The pane lists one row per job: the job's name, subtitled `{n}
exposure` or `{n} exposures`. With nothing queued it says `No scan
jobs queued` and `Add ticked exposures from the Preview window to
queue them here.` `Remove` (tooltip `Remove the highlighted job`;
screen-reader label `Remove job`) drops the highlighted job, and
`Run Scan Jobs` (tooltip `Run the queued scan jobs`; screen-reader
label `Run Scan Jobs`) runs every queued job in order, exposure by
exposure.

**Output names never overwrite.** A queued job writes the same
output names a live scan session writes (see [Named
batches](#named-batches)), and the numbering never starts over: with
a batch name it continues after the highest index already on disk —
a second run never restarts at 001 — and without one, the exposure
numbers take the first name with no output files. Running the same
jobs again writes new files and leaves the first run's files
untouched; the original scans are never modified.

**Stop is honest.** `Stop` (tooltip `Stop after the exposure in
progress (it finishes honestly)`; screen-reader label `Stop scan
jobs`) — like `Escape` — lands between exposures: the exposure in
progress finishes and its files are written. A multi-pass or
noise-reduction exposure finishes all its passes and is merged before
the run stops. The progress line counts the exposures scanned,
`2 of 6 exposures scanned` (with "…"; a failed exposure is counted
apart, as `1 failed` after a comma, never as scanned), and the summary
reports what happened: `Done — 6 of 6 exposures scanned`, or
`Stopped — 2 of 6 exposures scanned. The exposure already running finished first.`
when your Stop left exposures unscanned. A Stop pressed during the
last exposure lets the run finish, so it says `Done`. When some
exposures failed, a banner names the first one —
`roll, exposure 2 failed: <error>` — followed by `If the scanner
stopped answering, power-cycle it and wait for a solid green light;
then run the scan jobs again.` If the run itself breaks, the banner
reads `Scan jobs failed: <error>` with the same next step; if another
scan holds the scanner, it gives that reason with `Wait for the other
scan to finish, then click Run Scan Jobs again.` One exposure's
failure is recorded and the rest continue. A job whose output folder
cannot be created, read or written (its drive was unplugged, or the
folder or its parent is read-only) counts each of its exposures as
failed without scanning them, and the run carries on with the next
job. When another scan already owns the scanner (including a `Start
Scan` or `Preview` from Capture, or a `Test Scan`, `Scan
Selected Exposures…` or `Scan & Archive` from the preview window),
nothing is scanned and the summary says `The scanner is busy with
another scan` — one scanner, one session at a time.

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

## Editing existing files (the Edit pane)

*Screenshot: Edit pane — TODO (to be captured on a desktop session)*

The **Edit** pane (the **Develop** workspace's `Edit` view, `Ctrl+3`) edits TIFFs you
already have — converted outputs, older scans, anything — with **no
scanner attached**. Its one rule: the original file is never changed.
Saving always writes a new file beside it. With no file open the pane
says `Open a TIFF to edit it. The original file is never changed.`,
with an `Open Files…` button under it.

### Opening files

Four routes lead in:

- `Open Files…` at the top of the file list, or under the message while
  no file is open (TIFFs, and raw archives —
  see [Raw archive mode](#raw-archive-mode));
- **Library**: select a file and click `Open in Develop`;
- **Convert**: `Open in Develop` on the input row, or on a result
  row to edit that run's TIFF outputs;
- **Compare**: select an output and click `Open in Develop`.

(Before the four workspaces these buttons read "Open in Edit", "Edit"
and "Edit Selected Output".) Each one shows Develop's `Edit` view with
the file open.

"Open With" from the file manager opens one TIFF here too (and makes
it the Convert pane's input). A file that cannot be opened at all raises a banner at the top
of the pane, `Could not open {file}: {message}`, followed by `Check
that the file is a readable TIFF scan, then open it again.` Opening it
again reads it afresh, also when it is already in the file list. When
several files cannot be opened, one banner names them,
`2 files could not be opened: a.tif, b.tif`, followed by `Open them one
at a time to see why, and what to do about each.` When a
file's saved settings exist but cannot be read, the pane
toasts `Saved settings for {file} could not be read — starting from
defaults` and shows the file with default settings. When they were saved
by a newer version of Lumenosity, it toasts `Saved settings for {file}
were saved by a newer version of Lumenosity — starting from defaults`
instead.

A file opens looking exactly as it does on disk. The pane loads only
the settings saved for that file itself (its own
`<name>.tiff.densilume.json`, recording that file's name, or that
file's exact contents when a capture was renamed together with its
settings file), never the
settings of the capture it was made from, which are already part of
its pixels (GitHub #194). So a scan's `_adjusted` file, the deep file
of a 16-bit scan, and a raw-archive render saved in
`<archive>_renders/` open with default settings. To change a scan's
settings, open its capture (`<name>.tiff`, or `<name>_capture8.tiff`
for a deep scan) instead. The Convert pane's `Saved settings` row
still shows the capture's settings for an `_adjusted` or deep file.

A 16-bit greyscale TIFF, such as the app's own `16-bit grayscale`
output, opens with its real tones: its values are scaled down to the
8-bit range every edit works in (65535 becomes 255), so an upconverted
file shows exactly the tones of the scan it came from. Its edited copy
is 8-bit greyscale unless the settings ask for a deeper file.

The picture shows as soon as the file is read. The `Levels` and
`Curves` histograms fill in a moment later: they are counted from the
whole file in the background, so the window keeps responding while a
large scan opens (GitHub #352). Each file is counted once, so clicking
back to a file that is already open shows its histograms at once. With
`Negative conversion` on, the two histograms show the converted picture
instead, counted again after each change that affects it.

### Live preview and Save Edited Copy

The middle column is a live preview: move any slider and the image
re-renders (debounced, on a background thread). The adjustments are
the same `Adjustments` cards as in the Preview window — `Negative
conversion`, `Levels`, `Curves`, `Selective colour`, `Convert to black
and white`, `Film profile`, `Colour balance`, `Saturation` and
`Vibrance`, `Adaptive contrast`, `Sharpen`, `Grain reduction`, `Noise
reduction`, `Smart Heal` and `White balance` — and every one of them,
curves, colour and noise reduction included, is
rendered into the saved copy and stored in its settings file. The
`Before`/`After`
buttons switch between the unadjusted and the adjusted view, and the
zoom buttons fit the image, show it at its pixel size, or step the
zoom. Each open file keeps its own settings while the app runs —
switching files never loses unsaved work.

The fitted view shows a reduced copy (at most 1200 pixels on the long
edge), which keeps the live preview quick. At pixel size or closer, a
file larger than that copy is rendered whole at full resolution in the
background: the toolbar shows `Rendering at full resolution…` and then
`Full resolution`, and `Before`/`After` compare the real pixels — the
place to judge sharpening, grain and noise. Going back to pixel size
with the same settings reuses that render. If it cannot be made, the
status line says `Full-resolution view failed: …` and the reduced copy
stays on screen.

The `White balance` card's `Add Point`, the `Levels` card's `Pick
Black Point` / `Pick White Point` and the `Selective colour` card's
`Pick Hue` pipettes work on this canvas too.
After one click in the image the canvas goes back to the tool it was
using, including the `Retouch` brush. Neutral-point markers can be
dragged in any tool except an active `Retouch` brush. Every pick, move
or removal is one undo step.

`Save Edited Copy` writes **two new files** and leaves the original
byte-for-byte untouched:

- `<name>_edited.tiff` — the rendered image. If that name exists, the
  next free one is used (`<name>_edited-2.tiff`, `-3`, …): a save
  never overwrites anything.
- `<name>.tiff.densilume.json` — the settings sidecar (see
  [Saved settings (recipes)](#saved-settings-recipes)), replaced on
  each save so it always describes the latest settings. A settings
  file this version could not read is kept, not replaced (see
  [Settings files this version cannot read](#settings-files-this-version-cannot-read)).

A clean save toasts `Saved {render_name} and its settings`; anything
that goes wrong is reported in a banner at the top of the pane as
`Could not save: {message}`, followed by `Check that the file's folder
can be written and has free space, then click Save Edited Copy
again.` A save
that succeeded with something to tell you adds it after a dash:
`Saved {render_name} and its settings — {message}`. The message is,
for example, `the settings file this version could not read was kept
as <file>` (or `the settings file saved by a newer version of
Lumenosity was kept as <file>`), the note that a deeper render was not
available and the 8-bit file was written instead, `Local contrast: PIL
fallback — CLAHE in the filmscan venv did not run.` when local contrast
had to run as the fallback, `Noise reduction: median-filter fallback —
non-local means in the filmscan venv did not run.` when noise reduction
did (either way the save still happens, and says so rather than
refusing), or that an archive re-render used a different engine than
the archived render.

### Undo and redo

`Ctrl+Z` undoes the last settings change in the Edit pane and
`Ctrl+Shift+Z` redoes it, while Develop shows its Edit view. The two toolbar buttons do the same and
carry the tooltips `Undo (Ctrl+Z)` / `Redo (Ctrl+Shift+Z)`. Each open
file has its own history of the last 100 settings states, and an undo
restores a state exactly — the preview re-renders from it. Opening a
file, switching files and `Save Edited Copy` are not settings changes:
they never add an undo step, and saving an unchanged file keeps every
setting exactly as it was opened. In the `F1` shortcut list, under
`Editing`, `Ctrl+Z` reads `Undo the last settings change in Develop`
and `Ctrl+Shift+Z` reads `Redo the settings change you undid in
Develop`.

### Descreening a printed original

A photo scanned from a magazine or a book carries the dot pattern the
page was printed with, and it can show as moiré. The `descreen` step
(GitHub #99) removes it. It is a step in a settings file (a recipe), with
two values, and it has no control in the window yet:

- `lpi` — the print's screen frequency in lines per inch: `0` (off, the
  default), or a whole number from 65 to 200. The usual presets are 65,
  85, 100, 120, 133, 150, 175 and 200.
- `resharpen` — 0 to 1 (default 0): how much edge crispness to give back
  after smoothing.

The step reads the picture's own resolution, so only the print's `lpi` is
stored. The same step works on a scan of the page at any resolution, and it
travels with Copy and Paste, presets and Load Settings without needing a
change. The screen's period in pixels is the picture's dpi ÷ `lpi`; the
step smooths the picture over that distance, which removes at least 80% of
the screen at its own frequency (measured on a test pattern). Where a
colour print's inks overlap, the rosette pattern between them can keep
about half its strength, and a high `resharpen` brings some of it back.
Smoothing softens fine detail a little, so `resharpen` adds back an
unsharp mask as wide as the smoothing. At `lpi 0` nothing changes. The
step name shown in lists such as `Copy Selected Settings…` is `descreen`.
It runs on the scan's own pixels first, before `Smart Heal` (which would
otherwise take the printed dots for dust), Retouch and everything that
changes tone or colour.

It is a plain smoothing step, not a pattern-removal filter, and it has
limits. Below about 2 scan pixels per screen line (dpi ÷ `lpi` below 2),
the scanner has already folded the pattern into moiré, and the step
cannot undo that. Between 2 and 4 the step still removes the screen, but
less predictably. A picture that records no resolution is left unchanged,
because the step cannot tell how large the screen is. The live preview
works on a reduced copy and smooths it by the same distance on the page,
so it shows what the saved file will look like. A 16-bit or 48-bit output
cannot carry this step, so it is written as an 8-bit file and says why.

### The Retouch brush (clone and heal)

The `Retouch` group on the canvas toolbar (beside `Before`/`After`)
paints repair strokes onto the image. `Off`, `Clone` and `Heal` pick
the brush; the `Radius` and `Hardness` sliders shape it.

- `Off` — the starting choice: no brush, and the canvas pans and
  zooms as usual.
- `Clone` — copies pixels from a source spot onto the area you brush.
  `Ctrl+click` sets the source first (a marker shows it, and the
  brush marker follows the pointer). Brushing with no source paints
  nothing and toasts `Ctrl+click to set the clone source first`.
- `Heal` — fills the brushed area with the median of the pixels just
  around it, without copying from another spot.
- `Radius` — the brush size, 0.5% to 25% of the image's long edge.
- `Hardness` — the brush edge: 1.0 is a hard-edged disc, 0.0 fades
  linearly out from the centre.

One drag paints one stroke, and one stroke is exactly one undo step:
`Ctrl+Z` removes the whole stroke (see [Undo and redo](#undo-and-redo)).
Each stroke is stored as fractions of the image rather than pixels, so
it stays where you put it at any zoom and the saved copy renders it
exactly as previewed. Strokes are file-specific — they never travel
with `Copy Settings`, `Paste Settings`, a preset or the Queue's
`Settings File…` (see [Copy, paste
and presets](#copy-paste-and-presets)), and none of those ever
removes or replaces a file's own strokes — and switching to another
file resets the brush and its markers. The original file is never
modified: a stroke is applied when `Save Edited Copy` writes its new
files.

### The densitometer (measuring points)

The densitometer reads exact colour values from the image while you
adjust it: up to 8 pinned points, each showing its value **before**
(the file as opened) **→ after** (the current render).

- `Pick` — the toggle on the canvas toolbar (tooltip `Pick:
  Shift+click pins a densitometer point (up to 8); the Cursor line
  reads under the pointer`). With it on, **`Shift+click` pins the
  point** under the pointer; the cursor line reads wherever you point.
  `Pick` and the `Retouch` brush share the canvas: turning one on turns
  the other off. Turning `Pick` off returns the canvas to panning.
- `Densitometer` — the section above the settings toolbar. It opens by
  itself when you turn `Pick` on, when you pin a point and when you
  open a file that has pinned points; if you close it, adjusting the
  image leaves it closed.
- `Units` — how every reading is shown: `RGB 0–255`, `RGB %`, `HSL`,
  `LAB (D50)` or `Density`.
- `Sample` — how many pixels a reading averages: `1 × 1 preview px`
  (one pixel), `3 × 3 preview px` (the default) or `5 × 5 preview px`,
  a square centred on the point. Readings are taken at preview size
  (long edge at most 1200 px), so on a larger scan one preview pixel
  already covers several pixels of the file. At an image edge the square is cut to the pixels inside
  the image. The choice applies to the cursor readout and to the points
  you pin next; each pinned point keeps the size it was pinned with.
- The cursor line, `Cursor: {before} → {after}`, follows the pointer
  (`—` off the image, and again once the pointer leaves the canvas).
- Each pinned point is a row `{n}: {before} → {after}` with a remove
  button (tooltip `Remove point {n}`). On the image a numbered magenta
  square marks the point and the area it averages. With no points the
  section says `No pinned points. Turn on Pick and Shift+click the
  image to pin up to 8.`; a ninth pin is refused with the toast `Up to
  8 points can be pinned — remove one first`.

What the units mean:

- `RGB 0–255` — `R 128 G 64 B 32`; an average of several pixels shows
  one decimal.
- `RGB %` — each channel as a percentage of 255.
- `HSL` — hue in degrees, saturation and lightness in %.
- `LAB (D50)` — CIE L\*a\*b\* with the value read as sRGB, relative to
  the **D50** illuminant (the reference white of ICC colour
  management), computed from the sRGB and LAB profiles built into the
  imaging library.
- `Density` — `DR DG DB`, the optical density `−log10(value / 255)` of
  each channel: 0.00 is white, 0.30 is half the light. An 8-bit value
  cannot measure more than one level above black, so a value below 1
  shows as `≥2.41`.

The section's note says how the readings are taken: `Before is the
file as opened, after is the current render, both read at preview
size. A 16-bit file is read at its 8-bit preview values (0–255), not
at its own 16-bit values. LAB is relative to D50.` Preview size is the
image the live preview renders (its long edge is at most 1200 px), so
on a large file each preview pixel already averages several file
pixels — and a point's before and after always cover the same part of
the photo. Every edit works in the 8-bit range, so a 16-bit file is
measured at the 8-bit values its preview shows: its readings are on
the 0–255 scale, not the file's own 0–65535 values, and that is also
why `Density` stops at `≥2.41`.

Pinning or removing a point is one undo step. Points are part of the
file's settings, so `Save Edited Copy` keeps them in the sidecar and
they come back when you open the file again. They never change a pixel
of the saved copy, and like Retouch strokes they are file-specific:
`Copy Settings`, `Paste Settings` and presets never carry them.

### Copy, paste and presets

`Copy Settings`, `Copy Selected Settings…`, `Paste Settings` and the
`Presets` menu sit above the sliders. The same toolbar lives in the
Preview window, and both share one clipboard and the same preset
store.

- `Copy Settings` copies the whole settings recipe. `Copy Selected
  Settings…` opens a list of the current steps — each labelled with
  its step name, e.g. `levels`, `grain reduction` — and its `Copy`
  button takes only the ticked ones. Retouch strokes and densitometer
  points stay with their own file, so they are not listed. A file whose
  settings are only those has nothing to tick, and `Copy` then copies
  nothing (`Copied 0 setting(s)`).
- `Paste Settings` applies what was copied and toasts `Pasted {n}
  setting(s)`. A **partial** paste (or a
  preset) only **adds or replaces** settings — it never removes one; a
  whole-recipe paste replaces the whole set. With an empty clipboard
  it toasts `Nothing to paste — copy settings first`.
- Presets are named partial recipes, one JSON file per preset in
  `~/.config/densilume/presets/`. `Save as Preset…` names the current
  settings (entry placeholder `Preset name`, then `Save`); `Delete
  Preset…` removes one after the confirmation `Delete preset "{name}"?`.
  Applying one toasts `Applied preset "{name}"`.
- Saving under an existing preset's name updates that preset. A file
  name keeps only letters, digits, `.`, `_` and `-`, so names that
  differ only in spaces, punctuation or accented letters (`B&W punchy`
  and `B/W punchy`) would share one file; saving the second is refused
  with `A preset with a similar name already exists: "{name}"`, and
  the existing preset is left as it was. Pick a different name.
- A preset **saved by a newer version of Lumenosity** — one that uses a
  tool, a version of a tool, or an extra setting on a tool this version
  does not have — is not hidden (GitHub #304, #358). The `Presets` menu, the `Apply Preset to All
  Files…` list, the `Delete Preset…` list and the Queue's preset
  dropdown list it as `{name} (saved by a newer version)`. This
  version cannot apply it: choosing it says `Preset "{name}" was saved
  by a newer version of Lumenosity — it is kept, but this version cannot
  apply it`, and nothing changes. Updating Lumenosity makes it work
  again. If you save a preset under the same name, the newer file is
  kept first, byte for byte, as `<file>.newer-<n>.json.bak` in the
  presets folder (`-1`, or the next free number: an earlier kept file
  is never replaced), and the confirmation names it: `Saved preset
  "{name}" — the preset saved by a newer version of Lumenosity was kept
  as <file>`. To get it back, rename the kept file to end in `.json`.
  If the copy cannot be kept, nothing is saved. A preset file that is
  really broken is still left out of the lists, as before: that
  includes a known setting with a value out of range, even when the
  file also has a setting this version does not know. A misspelt
  setting name looks the same as a newer one, so it is listed and
  kept the same way.

### Saved profiles

A film profile is a file that holds one of two things: a **negative
conversion** with its curves, for one film on one scanner, or a **film
look**. The nine looks that come with Lumenosity are such files too. The
`Saved profiles` row sits right above `Film profile` in the Adjustments
panel, in the `Edit` pane and in the Preview window. It shows in Expert
mode only, because a profile can set curves and a look, which Beginner
mode does not show. The row's own text says what the last click did.

The `Profiles` menu (`Use, save, import, export or delete a film
profile`) lists your profiles, each with its kind behind its name
(`negative conversion` or `film look`); its tooltip says who made it,
which version it is and where its values come from.

- **Use one** by clicking it. It sets the tools it covers, where you can
  see and change every value, and it is one step for `Undo`. Like a
  preset it only adds or replaces: a conversion saved without curves
  leaves the picture's own curves alone. A negative conversion needs a
  colour scan, so a file with one grey channel is refused. Your film
  looks are also in the `Film profile` list.
- `Save as Profile…` saves what the panel shows now. `What to save`
  offers `Negative conversion` and `Film look`, as far as they are on: `A
  negative conversion is saved with its curves, a film look with its
  strength.` Give it a `Profile name`; `Made by (optional)` is for
  sharing and stays empty unless you fill it in. `Where the values come
  from` may not be empty: it starts as `my own settings — not
  manufacturer data`, and the honest answer is what makes a shared
  profile worth trusting. When you already have a profile of that kind
  with that name, Lumenosity asks `Replace profile "{name}"?` first:
  `Replace` puts the new one in its place and raises its version by one,
  `Cancel` changes nothing. Capitals make no difference: "Moody" and
  "moody" are one name. A name that one of Lumenosity's own profiles has
  is refused.
- `Import Profile…` copies a profile file someone gave you into your own
  profiles. It never replaces one you have: if the name is taken, the new
  one gets a number behind its name. A profile you already have is not
  added again: the row says `You already have "{name}"`. A file that is not a sound profile
  is refused and the row says why.
- `Export Profile…` writes any profile, also one of the nine looks, to a
  file you choose. To make a look of your own by the numbers, export
  one, change its `contrast`, `warmth` or `base_rgb` in a text editor,
  and import it again.
- `Delete Profile…` asks first. `Pictures already edited with it keep
  their settings.`

Your profiles are in `~/.config/densilume/profiles/`, one JSON file each.
A finished edit never needs them: a picture's settings hold the values
themselves, also for a film look. So a look from another computer, or one
you changed or deleted since, still shows in the `Film profile` list, as
`{name} (from this file)`, and the picture looks as it did.

### Apply a preset to every open file

`Apply Preset to All Files…` asks which preset to use, then applies it
to every file open in the pane, saving a new edited copy and sidecar
for each. The preset is added to the settings the pane shows for each
file, unsaved changes included, so each saved copy matches what the
pane shows afterwards. The status line counts the work with the same
sentence as the Queue's `Apply Preset` mode: `2 of 3 files saved` while
it runs (with "…") and `Done — 3 of 3 files saved` when it's finished,
with `1 failed` added after a comma when a file could not be saved. `Stop`
ends the batch honestly, after the file already running, with
`Stopped — 1 of 3 files saved. The file already running finished first.`

The finished sentence ends with `; {skipped} archive(s) skipped` when raw
archives are open too, because the batch only saves files. It ends with
`; {kept} settings file(s) this version could not read kept` when some
files had settings this version could not read, and with
`; {kept} settings file(s) saved by a newer version kept` when some had
settings saved by a newer version (see [Settings files this version cannot read](#settings-files-this-version-cannot-read)).
After a stop, the same parts follow as their own sentence.

### The guided workflow (`Guide`)

The `Guide` toggle in the pane header walks you through editing one
file in ten steps. One behaviour to notice first: the toggle and the
stepper bar appear when you open the first file, not before — the
guide is about editing a file, so it waits for one. On that first
file the stepper opens itself, unless you dismissed the guide for
good (see below).

Each step shows a title and a short instruction, then moves the
panel's focus to the tool the step is about. **The guide never
changes a setting** — it only moves focus. Every change stays yours
to make; the guide points at the tool and waits.

The controls below the step text:

- `Next` advances to the next step. Move past the last step and the
  bar closes; toggling `Guide` on again starts the walk over.
- `Back` returns to the previous step, and does nothing at the first
  step.
- `Skip` moves past the step without doing it. A step whose tools are
  not in the panel yet shows `This step's tools aren't available yet — press Skip` instead of moving focus, and `Skip` is the way on.
- `Don't show the guide again` closes the bar and keeps the guide
  closed from then on — the check is remembered between runs. Uncheck
  it to let the guide open itself again.

The ten steps, in order, exactly as the bar shows them:

1. `Frame the photo` — `Set the crop and rotation so the photo fills the frame. Drag the frame handles to trim away the borders and the film edge. Every later step works inside this crop.`
2. `Repair defects` — `Remove dust, scratches and small blemishes from the scan. Work zoomed in so you can see what each repair changes. Repair a large damaged area in small pieces rather than all at once.`
3. `Invert the negative` — `Turn the scanned negative into a positive image. Do this before the balance and tone steps, which expect a positive image.`
4. `Balance the colours` — `Set the white balance so the film base reads as neutral. Then pick a film look if you want one, or leave it off to keep the colours as scanned.`
5. `Shape the tone` — `Set the black point, the white point and the midtones so the photo has a full range. Use the curves when the levels alone cannot give the contrast you want.`
6. `Adjust the colour` — `Adjust the saturation and the colour balance once the tone is set. Keep the changes small and check each one against the preview.`
7. `Raise local contrast` — `Raise the contrast in the midtones so texture and detail stand out. Too much of it draws dark halos around strong edges, so ease it back if the edges look ringed.`
8. `Reduce grain and noise` — `Smooth away film grain and scan noise if they distract from the photo. Keep the strength low, because a strong setting also softens fine detail.`
9. `Sharpen the image` — `Sharpen last, after every other change, so the edges stay clean. Too much sharpening leaves bright halos along high-contrast edges.`
10. `Export the scan` — `Choose the format, bit depth and colour profile for the finished scan. The export is written as a new file; the original scan is never changed.`

The step order is not a hand-written list: it comes from the edit op
registry's canonical order — the order editing steps are applied in —
so the guide walks you through the tools in the same order a recipe
works through them.

## Export and archival best practices

*Screenshot: Export pane — TODO (to be captured on a desktop session)*

Export archives the **original scan plus the positive selected in
Compare**. The original is always the file the Convert pane converted
— however it got there (Scan pane, Library, "Open With" or the Convert
pane's own file chooser) — never just the last file scanned or opened.
The "Ready for Export" row confirms it: `Selected: <file>
(<size> MiB) from <original>`.

1. **`Choose destination…`** — the archive is a new subfolder
   `lumenosity_<YYYYMMDD_HHMMSS>` inside the destination you
   pick (remembered), so repeated exports never overwrite each other.
2. **`Embedded profile`** — the ICC profile assigned to the archived
   positive. The `Color Profile` group says: `The ICC profile to embed
   in the archived positive. Only an 8-bit TIFF can take one without
   changing; a JPEG, a 16-bit file or a profile that does not match the
   picture is archived without it, and the export says so.` The row's
   tooltip reads `ICC profile to embed in the exported positive, when it
   can be added without changing the file`.
   - **sRGB** — always available; if no sRGB file exists on the
     system, the app synthesizes a built-in sRGB profile.
   - **Adobe RGB (1998)** / **ProPhoto (ROMM RGB)** — listed only when
     their ICC files are present (searched first in
     `~/.local/opt/densilume/share/icc/`, then
     `/usr/share/color/icc` and `/usr/local/share/color/icc`).
   - **Custom profile file** — click the row to pick any `.icc`/
     `.icm` file; remembered.

   The profile is **embedded into the archived positive copy only** —
   the archived original stays byte-identical — and the assignment is
   recorded in the manifest. If the profile cannot be loaded, the
   export still completes with `ICC profile not assigned: <reason>`.

   The profile is embedded only when the positive can take it without
   losing anything: an 8-bit RGB (or RGBA) TIFF with an RGB profile,
   or an 8-bit greyscale TIFF with a grey profile. The rewritten TIFF
   keeps its pixels, compression and description. Any other positive —
   a 16-bit TIFF (NegPy's default), a JPEG, or a greyscale positive
   with an RGB profile (all three built-in profiles are RGB) — is
   archived byte-identical **without** the profile, and the manifest
   says why (see below). The export says so too: the completion status
   adds `<profile> was not embedded. <reason>` —
   for example `The positive has 16 bits per channel: adding a profile
   would mean re-encoding it, which can lose bit depth and metadata, so
   the positive was archived unchanged, without the profile.` — and the
   notification reads `Export complete — no ICC profile embedded`
   instead of `Export complete`.
3. **Options** — `Generate contact sheet` (default on) writes
   `contact_sheet.jpg`, a labeled 3-column grid of every output — but
   only when the run produced **more than one** output.
   `JPEG Quality` (1–100, default 95) sets its compression. The
   first row, `Raw archive`, changes what the archive holds — see
   [Raw archive mode](#raw-archive-mode).
4. **`Export Archive`** — enabled once a positive is selected, the
   original is known, and a destination is chosen. If the export
   fails, a banner at the top of the pane reads `Export failed: <reason>`
   followed by `Check that the destination folder exists, can be
   written and has free space, then click Export Archive again.`

### What the archive contains

```
lumenosity_<timestamp>/
├── <original scan>.tiff     # byte-identical copy, checksum-verified
├── <original scan>.tiff.densilume.json
│                            # the capture's recipe sidecar, when it
│                            # has one (issue #74)
├── <original scan>.tiff.lumenosity.meta.json
│                            # what is recorded about the picture and
│                            # when it was scanned, when anything is
│                            # (issue #116)
├── <original scan>.tiff.xmp # the same, as XMP, beside the original
│                            # copy and beside the positive
│                            # (<positive>.xmp), when anything is
│                            # recorded
├── <positive>              # chosen conversion, ICC profile embedded
│                            # when lossless, else byte-identical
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
choice, label, source, availability, embedded yes/no, and, when the
profile was not embedded, `embed_skip_reason`: a plain-language reason
such as a 16-bit or JPEG positive, or a colour-space mismatch — or
`embed_error` if the rewrite itself failed); the **other
adapters** (status, duration, warnings); the **recipe** (issue #74 —
`status` (`archived`, or `unreadable` for a sidecar that could not be
read — its `note` says `The settings sidecar was saved by a newer
version of Lumenosity (<reason>); it was not archived.` when a newer
version wrote it, or `The settings sidecar could not be read (<reason>);
it was not archived.` otherwise), `schema`, `sha256` (the canonical recipe hash), `steps`,
`archived_as`, `file_sha256`; `null` when the capture has no sidecar,
and an unreadable sidecar is noted but not archived); the
**metadata** (issue #116 — see below; `null` when nothing is
recorded); the **environment** (scanner
model and the 8-bit limitation note — the archive is honest about how
the scan was made); and the **options** in effect (contact-sheet JPEG
quality).

### Metadata: what the picture shows and when it was scanned

Lumenosity can record, for each picture: `title`, `description`,
`date_taken` (when the photo was taken, not when it was scanned),
`film_stock`, `camera`, `lens`, `roll_frame`, `photographer`,
`copyright` and `notes`. They live in a small file beside the capture,
`<capture>.lumenosity.meta.json`. Dates like 2026-12-01 or
2026-12-01 09:30 are accepted. There is no form for it in the window
yet; the file can be written by other parts of the app.

**The scan time is recorded when the scan happens.** Each scan from
`Start Scan` or the Preview window writes `captured_at` (UTC) into that
file; the time is taken when the scan starts. A multi-pass or
multi-sample exposure gets it on the merged file, and each exposure of
`Scan once, split into exposures` gets it on its own crop; the pass
files and the kept single capture get no record of their own. It is a
new small file beside the scan; the scan itself is exactly what the
scanner wrote, and a scan that worked never fails because this file
could not be written. A new scan saved over an earlier file is a new
picture: its record starts fresh, with the new scan time and none of
the earlier fields. The manifest's `captured_at_note` reads `recorded
when the scan started`, or `not recorded for this file` for a file
with no scan time (such as a scan made before this existed): the
manifest says so instead of guessing.

When you export, the archive gets the metadata in three places, and the
manifest's `metadata` block lists them:

- **The record** (`<original>.lumenosity.meta.json`) and an **XMP
  sidecar** next to each archived image (`<file>.xmp`), holding every
  field. The XMP is standard (`dc:title`, `dc:description`,
  `dc:creator`, `dc:rights`, `exif:DateTimeOriginal`,
  `exif:DateTimeDigitized`, `tiff:Model`, `aux:Lens`); the film stock,
  roll and frame and notes use the app's own `lumenosity:` names
  (namespace `https://github.com/NRC2021/lumenosity/ns/1.0/`, after the
  app's new name, Lumenosity).
- **EXIF inside the archived positive**: ImageDescription (the
  description, or the title when there is none), Artist (the
  photographer), Copyright, DateTimeOriginal (the date taken) and
  DateTimeDigitized (the scan time, in UTC, with OffsetTimeDigitized
  `+00:00` saying so). A date with no time reads as
  midnight in EXIF; the XMP keeps the date as written.
- **Your original scan copy is never rewritten.** Only the positive in
  the archive, which the archive owns, can receive EXIF, and only when
  that changes no pixel: a JPEG keeps its compressed image byte for byte,
  an 8-bit TIFF is rewritten with the same pixels, resolution,
  compression and colour profile. A compressed TIFF takes the text tags
  but not the dates (`a compressed TIFF cannot take EXIF dates; kept in
  the XMP sidecar`). A TIFF that cannot be rewritten without
  changing a pixel, such as a 16-bit one, is left untouched (`The
  positive was not rewritten: <reason>.`); a PNG or any other
  file is left untouched too (`The positive is a PNG file: metadata is
  only embedded in a TIFF or a JPEG.`). Text
  with characters EXIF cannot hold, such as an accented name, is not
  written to EXIF (`has characters EXIF text cannot hold; kept in the XMP
  sidecar`): the XMP has it exactly.

The manifest's `metadata.embedded` says whether EXIF was written
(`embedded`), which tags (`tags`), why not or what was left out
(`skip_reason`, `left_out`), and the final checksum. A metadata file that
cannot be read is noted (`The metadata record could not be read (…); it
was not archived.`) and left alone.

### Raw archive mode

The `Raw archive` switch — the first row of the **Options** group —
changes what Export writes. Its subtitle says it exactly:
`Untouched capture and its settings — no rendered positive`. It is a
per-export choice, not a setting: it is not remembered between
exports. With the switch on no rendered positive is needed —
`Export Archive` enables once the original scan and a destination are
known — and the completion status reports the archive folder where
the positive path usually appears, and names the capture it archived
(see below for why that can be a different file from the one shown):

```
Export complete: {archive_dir}
Archived capture: {capture}
Manifest: {manifest_path}
```

A raw archive holds the capture **exactly as scanned** plus the
settings that say how to develop it later — and **no rendered
positive**, so the frame can be re-derived whenever it is needed:

```
lumenosity_<timestamp>/
├── <original scan>.tiff     # byte-identical copy, checksum-verified
├── <original scan>.tiff.densilume.json
│                            # the capture's settings sidecar, when it
│                            # has one
└── export_manifest.json     # mode "raw-archive"
```

After a Preview-window scan, the file passed on to Export is the
`<name>_adjusted.tiff` copy (or, after a 16/48/64-bit scan, the
upconverted `<name>.tiff`), not the capture. The raw archive finds
the capture through the settings saved beside it and archives that
instead — `<name>.tiff`, or `<name>_capture8.tiff` after a deep scan
— so the settings are applied once, to the capture:

- For `<name>_adjusted.tiff`, the capture's settings come first, even
  when the `_adjusted` copy has settings of its own from a save in
  the Edit pane.
- `<name>.tiff` leads to `<name>_capture8.tiff` only when the file
  really is 16/48/64-bit. An 8-bit `<name>.tiff` is a capture itself:
  it is archived with its own settings or none, never with the
  settings of a `_capture8` file an earlier deep scan of the same name
  left behind.
- A deep scan made with **no** adjustments saves no settings, so
  nothing leads back to its capture: the raw archive then holds the
  upconverted `<name>.tiff` itself. To archive the 8-bit capture,
  export `<name>_capture8.tiff` instead.

If those settings are there but their capture is not, the export
fails with `Cannot archive {file}: its settings belong to the capture
{capture}, which is missing.` and writes nothing. Any other file with
no saved settings is archived as it is.

The manifest records the usual archive fields and adds four of its
own: `"mode": "raw-archive"`; `checksums`, the SHA-256 of every
archived file (the manifest cannot hash itself);
`render_fingerprint` — the reproducible identity of the archived
capture rendered with its settings, computed from the rendered pixels
(never the file bytes), with the render's mode, size and applied
steps; and `render_fingerprint_version`, which says how that
fingerprint was computed. Version 2 fingerprints a 16-bit greyscale
capture from its real tones, the same picture the Edit pane shows.
An archive without the field was written by an earlier version
(version 1), whose fingerprint for a 16-bit greyscale capture is of
an all-white picture; for every other capture the two versions give
the same fingerprint. Checking or opening an archive compares only
the checksums, so archives of either version keep working.

**An archive is never written to.** Export refuses to write into a
folder that already holds an archive, before anything is copied, and
the originals are never modified. When you re-edit an archive and
save, the render goes **beside** the archive — a sibling
`<archive>_renders/` folder — as `<name>_edited.tiff` (then
`<name>_edited-2.tiff`, `-3`, …; a save never overwrites) plus a
`.densilume.json` sidecar beside it that records the archived capture
and the settings the render was made from. Those settings are already
part of the render, so opening the render in Edit shows it as it is,
with default settings. The archived capture is never
touched: a re-edit never writes a byte inside the archive. A save
reports like any Edit-pane save with
`Saved {render_name} and its settings`. When the archive's fingerprint
recorded a different engine than this render used — say the archive
was made with local contrast as `cv2-clahe` and this machine fell back
to `pil-usm` — the toast adds `This render ran {step} with {now}, but
the archive was fingerprinted with {then}, so it will not match the
archived render.` Anything that goes wrong
surfaces as `Could not save: {message}` — including the defensive
refusal `archive save needs a Recipe, got {recipe!r}`, which a normal
re-edit never triggers.

**Opening an archive again.** In the Edit pane, choose `Open Files…`
and pick the archive's `export_manifest.json` — the `Raw archives`
filter lists them — or the archive folder itself. The pane labels the
open document `{folder} (raw archive)` in its file list, where
`{folder}` is the archive folder's name. A clean open shows one of
two notes:

```
Opened the untouched capture and its saved settings from the archive.
Opened the untouched capture from the archive; no saved settings were archived.
```

An archive with no archived settings opens with default settings,
exactly like a TIFF without a sidecar.

An archive whose settings were **saved by a newer version of
Lumenosity** is not damaged (GitHub #304). It opens the untouched capture
with default settings and says what the Edit pane says for any file
saved by a newer version: `Saved settings for {folder} were saved by a
newer version of Lumenosity — starting from defaults`. The archive is
not changed; saving renders a new copy beside it, as always.

**The checksum check.** Before an archive opens, every file listed in
the manifest's `checksums` is re-hashed: every archived file must
exist and match its recorded SHA-256, the manifest must name the
archived capture, and the archived settings (when present) must still
load. (Settings saved by a newer version of Lumenosity are not a
failure; see above.) An archive that fails any of this does not open; the banner
at the top of the pane says what is wrong with:

```
Archive {folder} failed its checksum check: {details}
```

`{folder}` is the archive folder's name and `{details}` lists each
problem — a missing file, a checksum mismatch, and so on. The banner
adds the next step: `A file in the archive changed after it was
written; open a backup copy of the archive instead.` The same
SHA-256 values let you verify an archive by hand years from now, as
with any other export.

**Hardware limits.** A raw archive holds the capture exactly as this
scanner path produced it, so two hardware limits shape what is in it
(see `docs/decisions/ADR-0006-scope-and-parity.md`):

- **There is no infrared dust removal on this scanner path.** No
  channel for hardware dust removal is exposed (probed 2026-11-29),
  so dust handling is software-only: the repair lives in the settings
  you archive and in the renders you make from them, and an archive
  never contains a hardware dust pass. Clean the film before scanning
  — the app cannot recover what was never captured.
- **There is no 48-bit capture.** Capture is 8-bit. The 16/48/64-bit
  output files the app can write are upconversions made after the
  scan (`studio/depth.py`), or averages of several 8-bit passes
  (`Noise reduction by averaging`), and are labelled as such — they
  are never deeper captured data. (The 2026-11-29 re-test was declined; the
  verdict is final.)

These are verified hardware limits, not bugs.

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

1. Open Capture, pick its `Calibration` view and click the "Scan File" row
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
   at `~/.local/opt/densilume/share/xmp/`) to
   `negadoctor_measured_<timestamp>.xmp` in the same folder, with the
   template's negadoctor Dmin replaced by your measured values (all
   other negadoctor settings are kept). The file is read back before
   the pane shows the saved path and the stored values; if the template
   has no usable negadoctor entry, a banner reads `Save failed: ...`
   and nothing is written. A scan that cannot be opened
   (`Could not open <file>: <reason>`), a measurement that fails
   (`Measurement failed: <reason>`) and a missing template
   (`The preset template is missing: <path>`) each raise a banner with
   the next step too.

**Using the preset:** the saved-preset label ends with `Develop ›
Convert still converts with darktable's standard colour preset, not
this one.` The Convert pane runs adapters with default options; the
darktable adapter accepts a custom XMP only through its `xmp_path`
option, when driving adapters from code or scripts.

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
  bundled tools live under `~/.local/opt/densilume/` (NegPy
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
of this scanner path, not a setting (the owner declined the 2026-11-29
re-test). The `Output Bit Depth` row's subtitle says the same, and
every export manifest records the limitation. Converters such as NegPy
produce 16-bit positives from the 8-bit scan, and the `Output Bit
Depth` row writes 16/48/64-bit output files — honestly labeled as
upconversions, with the 8-bit capture preserved as `*_capture8.tiff`.

### A file was ignored when I used "Open With"

Only `.tif`/`.tiff` files are routed; anything else is skipped with a
toast: `Not a TIFF scan — only .tif/.tiff files can be opened`. Rename
or convert the file to TIFF first, or pick it via the Convert pane's
input chooser (which also accepts `.ppm`).

### Where did my conversions go?

Every adapter writes to `<scanname>_converted/<adapter>/` **in the
same folder as the input scan**: `~/Scans/MyScan.tiff` converted with
NegPy and darktable gives `~/Scans/MyScan_converted/negpy/` and
`~/Scans/MyScan_converted/darktable/`. Converting the same scan again
writes into a new folder beside the first (`negpy-2/`, `negpy-3/`, …),
so earlier results are kept. Compare shows only file names — check
this layout on disk.

### The Export button won't enable, or it says "Original scan unknown"

`Export Archive` needs a positive selected in Compare, a known
original scan, and a destination. The original is the file the
Convert pane converted, and Export gets it together with the result
Compare selects first, so a destination is usually all that is
missing. If the row reads `Original scan unknown`, the positive
arrived without the file it came from: convert its scan again in
Develop › Convert, and the row changes to `Ready to export`.

If the last conversion produced no output — every converter failed —
Compare shows `The conversion produced no output files to compare.`
and Export shows `No positive selected` (`Select an output in
Library › Compare first`), even if an earlier conversion had a positive:
Export never archives a positive from a conversion other than the
last one. With `Raw archive` on, Export archives the scan that last
conversion read. Fix the converter (see its message in the Convert
pane) and convert again; the first result is then selected as usual.

### Resetting the app to defaults

Close the app and delete the settings file:

```bash
rm ~/.config/densilume/settings.json
```

The next start comes up with defaults (400 dpi, Flatbed, available
adapters checked, sRGB export profile). Scans and archives are
untouched.
