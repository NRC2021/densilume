# GUI redesign plan: workspace map and label map

- Issue: #252 (R0-1), amended by #405 · tracker #251
- Decision record: [`docs/decisions/ADR-0012-gui-redesign.md`](../decisions/ADR-0012-gui-redesign.md)
- Wireframes: [`docs/wireframes/`](../wireframes/README.md)
- Date: 2026-12-16 (label map re-run against `main` at `c358f68` on 2026-12-21); amended
  2026-12-27 (#405: River's layout decisions of 2026-12-21, ADR-0012 decisions 16–21);
  revised 2026-12-27 after Luz's review of #413 (one undo history in Capture, and the save
  button's name)
- Status: Accepted with ADR-0012 on 2026-12-22. The 2026-12-27 amendment waits for River's
  and then Luz's signatures on ADR-0012

This plan maps every control in today's eight panes and two windows (the main window
and the Preview window) to its new home in the redesign, and keeps the user-facing
labels stable unless the label map says otherwise. Source: `studio/ui/` as of `main` on
2026-12-16, and `docs/USER_MANUAL.md` as of `main` at commit `c358f68` (2026-12-21).

Since 2026-12-27 the map also carries River's layout decisions of 2026-12-21 (ADR-0012
decisions 16–21): D-scale (a divider, a tools panel that scrolls and folds, toolbars that
wrap), D-control (slider, typed value and reset on every adjustment, `Reset all`, Undo and
Redo in Capture too, Before/After/Split and `Pick Color` with a live readout in both
workspaces), D-later (a frame is its capture plus its settings; saving replaces its one
finished file), D-flow (`Develop these frames`; the selection follows you to Export),
D-roll (a whole-roll run in Jobs) and D-order (the looks come last).

The new structure (D1):

- **Capture** = Scan + Preview window + Calibration
- **Library** = Library + Compare
- **Develop** = Edit + Convert
- **Export** = Export
- **Jobs drawer** = Queue (Convert, Apply Preset, Scan Jobs)
- **Preferences** = Appearance (themes and layout) and other settings

## Workspace map

### 1. Main window shell (today) → shell (new)

| Today's control | New home | Notes |
|---|---|---|
| Sidebar rows: Scan, Library, Convert, Compare, Export, Queue, Calibration, Edit | Header workspace switcher: Capture, Library, Develop, Export; Jobs button | Capture is first and selected on plain launch (D-boot). Calibration row removed. |
| Header bar with main menu (About, Quit) | Header with workspace switcher, Jobs button, main menu (Preferences, About, Quit), status bar | Preferences is new (Ctrl+,). |
| Loading overlay while startup checks run | Loading overlay over panes only | The header stays usable. |
| Shortcut handling (Ctrl+1…8 pane switching, Ctrl+O/S/P/E/Z, Ctrl+Shift+Z, F1, Esc, \ in Preview) | D10 shortcut map | Ctrl+1–4 workspaces; Ctrl+J Jobs; Ctrl+, Preferences; Ctrl+? shortcuts dialog; Ctrl+W closes the window; Ctrl+O/S/P/E/Z/Shift+Z/Esc/F1/`\` kept (see D10). Since 2026-12-27 (D10 as amended): Ctrl+Z and Ctrl+Shift+Z work in Capture too, `\` works in Develop too, and Shift with the arrow keys moves a focused slider in fine steps. |
| Keyboard shortcuts help text | Shortcuts dialog (F1 or Ctrl+?) | Lists every key, no duplicate binding. |
| Toast overlay | Toast overlay | Unchanged; one shared feedback style (R1-2). |
| Open With: one TIFF opens Convert; several go to Queue; non-TIFF shows a skip toast | One TIFF opens Develop; several go to Jobs; non-TIFF keeps the skip toast | D-openwith; routed by the shell in R2-1. |
| Preferences (opened from the main menu; no separate window today) | Preferences, inside the main window (main menu or Ctrl+,) | No separate window (River, 2026-12-21); Appearance page (R2-3). |
| Window size: opens at 1200×800, and can't get smaller than the widest and the tallest pane, even a hidden one | The window opens no taller and no wider than the screen; its minimum size comes from the workspace on screen | D-scale (#258). Today's layout gets the same fix as a bug, #406 (decision 3). |
| No divider: fixed column widths in every pane | A draggable divider between the picture and the tools in every workspace | D-scale (#258); the app remembers where you left it (a new setting, D7). |
| Panes without a page-level scroll (Scan, Convert, Export, Calibration) | The tools panel scrolls on its own, and its sections fold away | D-scale (#258). Today's four panes get scrolling as a bug fix, #407 (decision 3). |
| Toolbars that never wrap | Toolbars wrap, or put their extra buttons in a menu | D-scale: no toolbar forces the window wider. The laptop wireframes show toolbars wrapping. |

### 2. Scan pane (today) → Capture workspace

| Today's control | New home | Notes |
|---|---|---|
| Pane heading "Scan" | Capture workspace header | Renamed (label map). |
| Scanner Status group | Capture › tools panel › Scanner Status | Also reflected in the status bar light. |
| Checking… | Capture › tools panel status line | Unchanged. |
| Refresh button | Capture › tools panel | Unchanged. |
| Scan Settings group | Capture › tools panel | Description moves to helper text; developer note removed. |
| Resolution combo | Capture › tools panel | Unchanged. |
| Source combo | Capture › tools panel | Unchanged. |
| Film Type combo | Capture › tools panel | Unchanged. |
| Output Bit Depth combo | Capture › tools panel | Unchanged. |
| Preview Quality combo | Capture › tools panel | Unchanged. |
| Output group | Capture › action bar and tools panel | `Save to…` moves beside `Add to Scan Jobs` (D8). |
| Save to… row | Capture › action bar | Opens folder chooser; shows folder name, full path in tooltip. |
| Output path label `/tmp/densilume_scan.tiff` | Removed | Replaced by the folder chosen in `Save to…` (default `<Pictures>/Densilume Scans`). |
| Batch name (optional) entry | Capture › tools panel | Unchanged. |
| Start Scan button | Capture › action bar | Unchanged (Ctrl+S). |
| Preview button | Capture › action bar | Unchanged (Ctrl+P); renders in Capture's canvas, no separate window. |
| Status text / scan result | Capture › status line / status bar | Unchanged texts; "N of M …" wording shared (R1-2). |
| Scanner status texts: Epson Perfection V550 — Ready; Scanner detected but not ready; No scanner detected; Scanner check failed | Capture › tools panel and canvas empty state; status-bar light | When no scanner: canvas says `Plug in a scanner to start scanning` (D-noscanner). |
| Save output chooser ("Choose scan output location") | Capture › `Save to…` folder chooser | Folder, not file (D8). |

### 3. Preview window (today) → Capture workspace (window removed)

| Today's control | New home | Notes |
|---|---|---|
| Separate window "Preview — Densilume Studio", title bar absent | Removed | No separate window; preview lives in Capture's canvas (D-boot). |
| Tool: Draw / Pan / Pick Color | Capture › canvas toolbar | Unchanged labels. The active tool is always highlighted (D-control). |
| Pick Color readout "—" and RGB/mm position | Capture › canvas status line | Unchanged template, `RGB(r, g, b) at (x mm, y mm)`. It now follows the pointer live, as Develop's does (D-control). |
| Use as white balance | Capture › canvas toolbar (Pick Color tool) | Unchanged. |
| Zoom out, Zoom in, Fit, 100% | Capture › canvas toolbar | Unchanged. |
| View: Before / After / Split | Capture › canvas toolbar | Unchanged labels; `\` flips Before/After (from Split to Before). Split shows left half without adjustments and right half with them. |
| Detect Frames button | Capture › canvas header / Frames section | Unchanged (no new scan). |
| Sensitivity: 50 menu button + Detection sensitivity slider | Capture › Frames section | Unchanged labels. |
| Layouts: Save…, Load, Rename…, Delete | Capture › Layouts row | Delete asks first (R3-1). |
| Exposures group / exposure list / row checkboxes | Capture › tools panel › Exposures | Each exposure's settings always visible when selected. |
| + Add Exposure | Capture › Exposures section | Unchanged. |
| Exposure row remove button | Capture › Exposures row | Unchanged icon; accessible name. |
| Exposure Settings group | Capture › tools panel › Exposure Settings | Always shown for the selected exposure. |
| Brightness, Contrast | Capture › Exposure Settings | Unchanged. |
| Multi-pass capture (auto-align and merge) | Capture › Exposure Settings | Unchanged. |
| Extra-pass brightness offset | Capture › Exposure Settings | Unchanged. |
| Noise reduction by averaging | Capture › Exposure Settings | Unchanged. |
| Copy/paste/presets toolbar: Copy Settings, Copy Selected Settings…, Paste Settings, Presets (Save as Preset…, Delete Preset…) | Capture › tools panel › Adjustments, at the top | Unchanged labels. The same toolbar as Develop's, acting on the selected exposure's settings. Pasting settings or applying a preset is one undo step (D-control, #409). |
| Adjustments panel (every adjustment tool, for the selected exposure) | Capture › tools panel › Adjustments | Shown as accordion or tabs, like Develop's (R2-2); tool API unchanged. Since #245 every scan applies these tools, so they sit beside the exposure they apply to. Its status messages are unchanged. D-control: every adjustment has a slider, a typed value and its own reset, and `Reset all` sits in the panel's header, as in Develop. A setting that won't reach the scanned file says so on its own tool, not in a toast (#261). |
| New: Undo (Ctrl+Z), Redo (Ctrl+Shift+Z) | Capture › canvas toolbar | The same buttons, tooltips and keys as Develop's, in the same place. Capture keeps one history for the whole preview, in the order the changes were made: every exposure's settings, and adding, removing, moving or resizing its box. Undo selects the exposure it changed, so a deleted box comes back (ADR-0012 D10; Luz's review of #413, River, 2026-12-27). Undo never undoes a scan or touches a file (D-control, #409). |
| Saved settings row | Capture › Exposure Settings | Unchanged. |
| Save Settings to Capture | Capture › Exposure Settings | Renamed `Save Settings to Scan File` (label map). |
| Load Settings from Capture… | Capture › Exposure Settings | Renamed `Load Settings from Scan File…` (label map). |
| Scan once, split into exposures | Capture › tools panel | Unchanged. |
| Test Scan | Capture › action bar | Result shows inside Capture (R3-1). |
| Scan Selected Exposures… | Capture › action bar | Unchanged. |
| Stop | Capture › action bar | Unchanged wording. |
| Convert with: | Capture › action bar | Moved into the action bar's conversion selector. |
| Scan & Archive | Capture › action bar | Unchanged. |
| Add to Scan Jobs | Capture › action bar | `Save to…` sits beside it; unchanged label. |
| New: Develop these frames | Capture › action bar | After a strip is scanned, Capture stays on it, ready for the next strip; this opens the new frames in Develop, each with its own scan settings (River's decision 4 and D-flow; #261, #408). |
| Status line and "0 exposures" count | Capture › status line | Unchanged. |
| Preview window test-scan dialog (Test Scan — Densilume Studio) | Inside Capture's canvas/result area | No pop-up. |

### 4. Calibration pane (today) → Capture › Film base tool

| Today's control | New home | Notes |
|---|---|---|
| Pane heading "Calibration" | Removed | Calibration is no longer a pane (R3-3). |
| Scan File row / Choose a TIFF scan | Current Capture or Develop picture | No separate file chooser; the tool works on the open picture. |
| Preview group / reduced view | Capture and Develop canvas | The picture is the preview. |
| Film Base Region description | Capture / Develop canvas tool `Film base` | Drag a box on the picture; live mean RGB, Dmin and pixel count. |
| Measure Dmin | `Film base` tool | Live readout replaces the button. |
| Measured Dmin row and "Not measured yet" | `Film base` readout | Unchanged meaning; live values. |
| Region is empty message | `Film base` readout | Unchanged. |
| Save as Preset group heading | `Film base` panel | Heading removed; the `Save darktable XMP preset` button below it moves into the Film base panel, label unchanged. |
| X position, Y position, Width, Height spins | Film base panel / `Edit box…` | Exact box geometry; keyboard arrows move the box and Shift+arrows resize it. |
| Save darktable XMP preset | `Film base` panel | Unchanged label; uses the box measurement (also per-roll base lock from #89). |
| Generate custom negadoctor preset row (the row that holds `Save darktable XMP preset`) | `Film base` panel | Unchanged label. Missing from this map until #257 (Luz, 2027-01-01). |
| New: Edit box… | `Film base` panel | Exact numeric entry; keyboard arrows/Shift+arrows move and resize. |

### 5. Library pane (today) → Library › Browse

| Today's control | New home | Notes |
|---|---|---|
| Pane heading "Library" | Library workspace › Browse view | Unchanged workspace name. |
| Refresh button | Library › Browse toolbar | Unchanged. |
| Open in Edit button | Library › Browse toolbar | Renamed `Open in Develop`. |
| Scan Directory row / chooser | Library › directory row | Unchanged. |
| Thumbnails and file list | Library › Browse grid/list | Click selects; double-click or Enter opens in Develop. |
| "No scans here yet" empty state | Library › Browse empty state | Unchanged. |
| New: Export Selected | Library › Browse toolbar | Exports the selection. |

### 6. Compare pane (today) → Library › Compare view

| Today's control | New home | Notes |
|---|---|---|
| Pane heading "Compare" | Library › Compare view | Tab inside Library. |
| Result cards with previews and stats | Library › Compare cards | Keyboard selectable; accessible names and tooltips. |
| Edit Selected Output button | Library › Compare toolbar | Renamed `Open in Develop`. |
| Empty state "No results yet" / "Loading preview…" / "The conversion produced no output files to compare." | Library › Compare | Unchanged. |
| New: Export Selected | Library › Compare toolbar | Exports the selected result. |

### 7. Edit pane (today) → Develop workspace

| Today's control | New home | Notes |
|---|---|---|
| Pane heading "Edit" | Develop workspace header | Renamed `Develop`. |
| Open Files… button (and Ctrl+O) | Develop › filmstrip toolbar / action bar | Unchanged; Ctrl+O opens into Develop. |
| File list | Develop › filmstrip | Filmstrip can be hidden; item switcher replaces it. |
| Open a TIFF to edit it… empty state | Develop › canvas empty state | Unchanged. |
| Canvas view toolbar: Fit, 1:1 (tooltip), Zoom in, Zoom out, Before/After toggles | Develop › canvas toolbar / header | Unchanged labels and tooltips. `Split` is added, and `\` flips Before/After as it does in Capture (D-control). |
| New: Split | Develop › canvas toolbar | Same as Capture's: left half without adjustments, right half with them (D-control). |
| New: live colour readout | Develop › canvas status line | The colour under the pointer, with the same template as Capture's, `RGB(r, g, b) at (x mm, y mm)` (D-control, #265). |
| Canvas header slot (Retouch and Guide) | Develop › canvas header | Unchanged position in the canvas header. |
| Adjustments group | Develop › tools panel | Shown as accordion or tabs (R2-2); tool API unchanged. Every adjustment has a slider, a typed value and its own reset (D-control). The panel scrolls on its own and its sections fold away (D-scale). |
| New: Reset all | Develop › tools panel › Adjustments header (the same in Capture) | Puts every adjustment back to its default in one undo step (D-control, #265). |
| Levels tool: Channel:, Stacked, Show clipping, Use master levels, Levels — drag…, per-channel levels, In/Out | Develop › tools panel › Levels | Unchanged labels. |
| Curves tool: Channel, Preset, curve editor, In, Out | Develop › tools panel › Curves | Unchanged. |
| Film profile row + description | Develop › tools panel › Film profile | Unchanged. |
| Sharpen row / amount | Develop › tools panel › Sharpen | Unchanged. |
| Grain reduction row / strength | Develop › tools panel › Grain reduction | Unchanged. |
| Smart Heal switch, Heal sensitivity, note | Develop › tools panel › Smart Heal | Unchanged. |
| White balance row, Reset button, pick hint | Develop › tools panel › White balance | Unchanged. `Pick Color` sits in this panel (#265), and the colour under the pointer shows live in the canvas status line (D-control). |
| Recipe toolbar: Copy Settings, Copy Selected Settings…, Paste Settings | Develop › recipe toolbar | Unchanged. |
| Presets menu: Copy, Save as Preset…, Delete Preset… | Develop › recipe toolbar | Unchanged. |
| Preset name entry, Save, Cancel, Delete | Develop › recipe toolbar dialog | Unchanged; uses Adw.AlertDialog. |
| Retouch group: Off, Clone, Heal, Radius, Hardness | Develop › canvas header | Unchanged. |
| Guide group: Guide, Back, Skip, Next, Don't show the guide again | Develop › canvas header | Unchanged. |
| Undo (Ctrl+Z), Redo (Ctrl+Shift+Z) | Develop › canvas toolbar, in the same place as Capture's | Unchanged labels and keys. They now work in Capture too (D-control). |
| Save Edited Copy | Develop › action bar | Renamed `Save Picture` (River, 2026-12-27; label map). Saving writes the picture's one finished file and its settings file, and each later save replaces that same finished file: no more `_edited-2`, `-3` (River's decision 1, D-later; #265, #408). A finished file changed outside the app is never replaced: the save uses a new name and says so (D-later). The capture, or the TIFF you opened, is never touched. |
| New: scanned frames from `Develop these frames` | Develop › filmstrip | Each opens with exactly the settings it was scanned with, and every change re-renders from its capture, never from a new scan (D-later, #408). |
| Apply Preset to All Files… | Develop › action bar | Unchanged. |
| Stop | Develop › action bar | Unchanged. |
| Status line and saved/error messages | Develop › status line / toast | Unchanged wording (R1-2 style). |

### 8. Convert pane (today) → Develop › Convert panel

| Today's control | New home | Notes |
|---|---|---|
| Pane heading "Convert" | Develop › Convert panel | A panel inside Develop (R3-6). |
| Input Scan row / chooser | Develop › Convert panel input | Unchanged; Ctrl+O opens files into Develop. |
| Saved settings row | Develop › Convert panel | Unchanged. |
| Clear button | Develop › Convert panel | Unchanged. |
| Open in Edit button | Develop › Convert panel | Renamed `Open in Develop`. |
| Converter Adapters group, adapter ticks | Develop › Convert panel | Shared converter selection with Jobs (`engines`, D9). |
| Frames group: Detect frames, Frames selected for conversion, Convert Selected Frames, Convert this frame | Develop › Convert panel › Frames | Unchanged labels. |
| `Edit` button (output rows) | Develop › Convert panel | Renamed `Open in Develop`. |
| Convert button / "Convert this frame" | Develop › Convert panel | Unchanged. |
| Recovery group: Max retries, Retry backoff (seconds), Timeout per adapter (seconds) | Develop › Convert panel › Recovery | Unchanged. |
| Results group, no-results empty state | Develop › Convert panel › Results | Shows only this run. |
| New: Compare Results | Develop › Convert panel results | Opens the results in Library › Compare. |
| New: Stop | Develop › Convert panel | Stops between converters with honest wording. |

### 9. Queue pane (today) → Jobs drawer

| Today's control | New home | Notes |
|---|---|---|
| Pane heading "Queue" | Jobs drawer header | Renamed `Jobs`; opens from any workspace (Ctrl+J). |
| Pane mode switcher: Convert, Apply Preset, Scan Jobs | Jobs drawer modes: Convert, Apply Preset, Scan Jobs | Names already exist; chosen mode is remembered. |
| Convert mode: Scan Files group, Add Files…, Clear Queue, Batch files list, Adapters group, Run Queue, empty state `Queue is empty` | Jobs › Convert | Unchanged labels. |
| Stop (Apply Preset and Scan Jobs today; missing in Convert) | Jobs › Convert, Apply Preset and Scan Jobs | Stop added to Convert (R3-7). |
| Apply Preset mode: Preset Files group, Add Files…, Clear Queue, Batch files list, Preset combo, `Settings File…`, Apply Preset, Stop | Jobs › Apply Preset | Unchanged labels; `Settings File…` opens a settings/recipe file. |
| Scan Jobs mode: No scan jobs queued, Remove job, Run Scan Jobs, Run the queued scan jobs, Stop | Jobs › Scan Jobs | Unchanged labels and accessible names. |
| New: Jobs button badge and status-bar progress | Header and status bar | Badge counts active jobs; progress shows while drawer is closed. |
| New: the whole-roll run: Whole Roll, Run Whole Roll, Auto on every frame, Stop | Jobs › Whole Roll | One run for the strip in Capture: it detects or lays out every frame, scans them all, converts them in-house with the roll's film-base lock (#89), optionally runs Auto on each frame, and exports every finished picture. Progress by frame and step, in the drawer and the status bar; Stop takes effect between frames (D-roll, #412). The three new labels are proposals that #412 settles. |

### 10. Export pane (today) → Export workspace

| Today's control | New home | Notes |
|---|---|---|
| Pane heading "Export" | Export workspace header | Unchanged. |
| Ready for Export group | Export › summary slot | Unchanged heading. It names both files before you export: the picture being exported and the original scan archived beside it (#268). |
| New: Develop results | Export › summary slot | The frames selected in Develop are there when you switch to Export. Each finished picture is archived with its capture, byte for byte, as the original, and the export record names the settings the picture was made with (D-flow, #410). Results from the outside converters still come through Library › Compare (D9). |
| New: roll export: Selected frames, Whole roll | Export › summary slot | Every finished picture on one roll in one go, each with its capture as the original, and one contact sheet for the roll. Progress counts frames; `Stop` takes effect between frames; frames without a finished picture are listed as skipped (#411). The two new labels are proposals that #411 settles. |
| Output Directory row / Choose destination… / Not selected | Export › destination slot | Unchanged. |
| Color Profile group / Embedded profile / Custom profile file | Export › colour profile slot | Unchanged. |
| Options group / Raw archive / Generate contact sheet | Export › options slot | Unchanged. |
| Contact Sheet group / JPEG Quality | Export › contact sheet slot | Unchanged. |
| Export Archive button | Export › action bar | Unchanged (Ctrl+E from any workspace). `Stop` sits beside it for a roll export (#411). |
| Empty states: Nothing to export yet; Ready to export; No positive selected | Export › summary / disabled action reason | Unchanged; disabled Export names what's missing. |
| File sizes | Export › summary | One shared formatter: 300 KiB, 1.5 MiB, 2.0 GiB (never "0 MiB"). |

## Label map

Labels stay the same unless listed under **Changed** or **New** (D11). The unchanged
list includes every UI label, option, message and tooltip quoted in the user manual at
`main` commit `c358f68` (2026-12-21). Paths, file names, manifest keys, code keys, shell
commands and example names the user types are not labels.

Two rules from D11 cover what this list can't name:

- **Strings that name a removed pane or window** are reworded to name its new home, in
  the R2/R3 issue that moves the control, whether or not they are listed here. For
  example "check the Scan pane" becomes "check Capture", and "No file is open in the
  Edit pane" becomes "No file is open in Develop". This covers code strings the manual
  doesn't quote: the Ctrl+O and Ctrl+1–7 help lines, and the "…in the Edit pane"
  tooltips in Library, Compare and Convert.
- **Labels added after `c358f68`** (the tool pull requests #153, #161–#164 and later
  ones) stay unchanged, unless they name a removed pane or window, when the first rule
  applies.

### Changed labels

How the S5 test (`tests/test_reachability.py`, #257) reads this table: it takes only the
labels in backticks. A control passes under its old label or its new one, because some
renames land in a later issue than the one that moves the control (Luz, 2027-01-01). A
`Removed` row retires a control only when it names the issue that removes it.

| Old label | New label | Where |
|---|---|---|
| `Scan` (pane heading) | `Capture` | Workspace switcher and header; Ctrl+1 |
| `Edit` (pane heading) | `Develop` | Workspace switcher and header; Ctrl+3 |
| `Queue` (pane heading) | `Jobs` | Header button and drawer; Ctrl+J |
| `Scan pane` (sidebar row) | Removed (#257) | The sidebar; the `Capture` switcher button replaces it |
| `Library pane` (sidebar row) | Removed (#257) | The sidebar; the `Library` switcher button replaces it |
| `Convert pane` (sidebar row) | Removed (#257) | The sidebar; Develop's `Convert` view replaces it |
| `Compare pane` (sidebar row) | Removed (#257) | The sidebar; Library's `Compare` view replaces it |
| `Export pane` (sidebar row) | Removed (#257) | The sidebar; the `Export` switcher button replaces it |
| `Queue pane` (sidebar row) | Removed (#257) | The sidebar; the `Jobs` button replaces it |
| `Calibration pane` (sidebar row) | Removed (#257) | The sidebar; Capture's `Calibration` view replaces it |
| `Edit pane` (sidebar row) | Removed (#257) | The sidebar; Develop's `Edit` view replaces it |
| `Open in Edit` | `Open in Develop` | Library, Compare, Convert panel |
| `Edit Selected Output` | `Open in Develop` | Library › Compare |
| `Edit` (output-row button in Convert) | `Open in Develop` | Develop › Convert panel |
| `Measure Dmin` | `Film base` | Canvas tool name; readout keeps `Measured Dmin` and adds Mean RGB and pixel count |
| `Save as Preset` (Calibration group heading) | Removed (#263): the heading goes, and the button below it keeps its label | Calibration moves into the Film base panel |
| `Scanner found but not ready — see the Scan pane` | `Scanner found but not ready — see Capture` | Scanner status message |
| `The preview window is scanning — stop it first.` | `Capture is scanning — stop it first.` | Capture stop/refusal message |
| `Add ticked exposures from the Preview window to queue them here.` | `Add ticked exposures from Capture to queue them here.` | Jobs › Scan Jobs empty state |
| `Settings loaded from {name} — not applied in this window: {tools}` | `Settings loaded from {name} — not applied in Capture: {tools}` | Capture status message (was the Preview window) |
| `Preview — Densilume Studio` (now `Preview — Lumenosity`) | Removed (#261) | The Preview window's title; the window is removed (D-boot) |
| `Save Settings to Capture` | `Save Settings to Scan File` | Capture › Exposure Settings. River's choice, 2026-12-21: "Capture" now names only the workspace |
| `Load Settings from Capture…` | `Load Settings from Scan File…` | Capture › Exposure Settings. Same choice |
| `Save Edited Copy` | `Save Picture` | Develop › action bar. River's choice, 2026-12-27, from Luz's review of #413: saving now replaces the picture's one finished file (D-later), so "copy" is no longer true |
| `Ctrl+8 — Switch to the Edit pane` | Removed (#257); Ctrl+3 switches to Develop | Shortcut help text (D10) |
| `Ctrl+8` | Removed (#257); Ctrl+1–4 select the workspaces | Shortcut key (D10) |
| `Ctrl+Z — Undo the last settings change in the Edit pane` | `Ctrl+Z — Undo the last settings change in Capture and Develop` | Shortcut help text (D10, amended 2026-12-27: undo works in Capture too, #409). Until #409, #257 writes "in Develop" (Luz, 2027-01-01) |
| `Ctrl+Shift+Z — Redo the settings change you undid in the Edit pane` | `Ctrl+Shift+Z — Redo the settings change you undid in Capture and Develop` | Shortcut help text (D10, amended 2026-12-27). Until #409, "in Develop" |
| `Ctrl+W` | Kept key, new meaning: closes the window instead of quitting | Shortcut key (D10) |
| `F1` | Kept: shows the shortcuts dialog; Ctrl+? is added | Shortcut key (D10) |

### New labels

| Label | Where |
|---|---|
| Capture | Workspace switcher |
| Library | Workspace switcher |
| Develop | Workspace switcher |
| Export | Workspace switcher |
| Jobs | Header button and drawer |
| Menu | Header button that opens the main menu (Preferences, About, Quit) |
| Browse | Library workspace view that holds the Library pane (River R2, 2026-12-30; #257) |
| No jobs running | Status bar, middle, while no job runs |
| Preferences | Main menu and the Preferences page title |
| Appearance | Preferences page |
| Preview again | Capture action bar |
| Plug in a scanner to start scanning | Capture canvas empty state |
| Film base | Capture and Develop canvas tool |
| Edit box… | Film base panel |
| Open in Develop | Library, Compare, Convert panel |
| Export Selected | Library › Browse and Compare |
| Compare Results | Develop › Convert panel results |
| Use the theme's layout | Preferences › Appearance |
| Keep this look? | First use of a non-built-in theme |
| Replace | Import with a duplicate theme id |
| Keep Both | Import with a duplicate theme id |
| Import Theme… | Preferences › Appearance |
| Export Theme… | Preferences › Appearance |
| Remove | Preferences › Appearance (theme removal) |
| Duplicate and Edit | Preferences › Appearance |
| Film Gate | Signature built-in theme (name chosen by River, 2026-12-18) |
| Stop Bath | Built-in theme: neutral dark studio (name chosen by River, 2026-12-19) |
| Native | Built-in theme (name kept after the 2026-12-19 search) |
| Fair Weather | Built-in theme (name kept after the 2026-12-19 search) |
| Wet Floor | Built-in theme (name kept after the 2026-12-19 search) |
| Dial-Up | Built-in theme (name kept after the 2026-12-19 search) |
| Develop these frames | Capture action bar (River's decision 4, 2026-12-21; #261) |
| Reset all | Adjustments header in Capture and Develop (D-control, 2026-12-21; #265) |
| Whole Roll | Jobs drawer mode for the whole-roll run (proposal; #412 settles it) |
| Run Whole Roll | Jobs › Whole Roll start button (proposal; #412 settles it) |
| Auto on every frame | Jobs › Whole Roll switch, off unless switched on (proposal; #412 settles it) |
| Frame {n} of {total}: {step} | Whole-roll progress in the drawer and the status bar, for example `Frame 3 of 36: converting` (proposal; #412 settles it, following the shared wording from #255) |
| Selected frames | Export › summary: export the frames selected in Develop (proposal; #410 and #411 settle it) |
| Whole roll | Export › summary: export every finished picture on one roll (proposal; #411 settles it) |

The labels marked "proposal" are drawn in the wireframes so every control has a place.
The issue that builds the control settles the final text and updates this map.

### Open label questions

- **`Save Edited Copy` → `Save Picture`** (River, 2026-12-27; settled). Since River's
  decision 1 (2026-12-21), saving no longer writes a new copy: it writes the picture's one
  finished file, and later saves replace it. In the review of #405's pull request (#413),
  Luz pointed out that "copy" is no longer true and suggested `Save Picture`, and River
  chose it. The Changed labels table lists it, and the Develop wireframes show it.

### Unchanged labels shown in the wireframes but not quoted in the manual

These keep their exact text. They are today's group titles and tooltips in `studio/ui/`
(checked at `main` commit `892c66d`), which the user manual doesn't quote:

- Group titles: `Scanner Status`, `Scan Settings`, `Exposures`, `Ready for Export`,
  `Output Directory`, `Options`, `Contact Sheet`, `Custom profile file`, `Input Scan`,
  `Converter Adapters`, `Frames`, `Recovery`, `Results`, `Scan Files`, `Batch files`,
  `Adapters`
- Buttons, rows and tooltips: `Zoom out`, `Zoom in`, `Not selected`, `Clear`,
  `Detect frames`, `Convert this frame`, `Frames selected for conversion`

### Unchanged labels quoted in the user manual

Each label keeps its exact current text (old label = new label). Dynamic messages
are listed with their template text. Shortcut keys and help lines are covered above
and in D10. `Save Edited Copy` left this list on 2026-12-27, when River renamed it
`Save Picture` (see Changed labels).

- `(built-in)`
- `(unavailable)`
- `+ Add Exposure`
- `1 exposure scanned to …`
- `100%`
- `16-bit grayscale`
- `2 passes`
- `4 passes`
- `48-bit RGB (16-bit per channel)`
- `48/64-bit output: available`
- `48/64-bit output: not available`
- `64-bit RGBA (16-bit per channel)`
- `8 passes`
- `8-bit RGB (no conversion)`
- `A preset with a similar name already exists: "{name}"`
- `Add Files…`
- `Add scan files to apply the preset to.`
- `Add scan files to the preset list`
- `Add to Scan Jobs`
- `Add to scan jobs`
- `Added "{name}" to Scan Jobs`
- `Adjust the colour`
- `Adjust the saturation and the colour balance once the tone is set. Keep the changes small and check each one against the preview.`
- `Adjustments`
- `After`
- `Applied preset "{name}"`
- `Apply a preset or a settings file to every TIFF in the list.`
- `Apply a settings file`
- `Apply a whole recipe file to every TIFF in the list`
- `Apply Preset`
- `Apply preset`
- `Apply Preset to All Files…`
- `Apply the selected preset to every TIFF in the list`
- `Approximate preview; the final render runs at full resolution.`
- `archive save needs a Recipe, got {recipe!r}`
- `B`
- `Back`
- `Balance the colours`
- `Batch name`
- `Batch name (optional)`
- `Before`
- `Black point`
- `Blue`
- `Blue levels`
- `Brightness`
- `brightness and contrast are scanner capture settings, and one capture covers every ticked exposure`
- `Built-in layouts can't be renamed or deleted — load it and use Save… to keep your own copy.`
- `Capture is 8-bit (verified V550/epkowa limit); output files are upconverted after the scan.`
- `Channel`
- `Channel:`
- `Checking 48/64-bit output support…`
- `Checking the converters…`
- `Checking…`
- `Choose a settings file`
- `Choose destination…`
- `Choose the format, bit depth and colour profile for the finished scan. The export is written as a new file; the original scan is never changed.`
- `Clear Queue`
- `Clone`
- `Contrast`
- `Conversion not started — can't create <folder>: <reason>`
- `Convert`
- `Convert Selected Frames`
- `Convert with:`
- `Converters: <n> of <total> available`
- `Converting with <adapter> (<n>/<total>)…`
- `Copy`
- `Copy Selected Settings…`
- `Copy Settings`
- `Could not save: {message}`
- `Ctrl+click`
- `Ctrl+click to set the clone source first`
- `Ctrl+Q`
- `Ctrl+Shift+Z`
- `Ctrl+Z`
- `Curves`
- `Curves — click the curve to add, drag to move, right-click to delete`
- `Delete`
- `Delete preset "{name}"?`
- `Delete Preset…`
- `Detailed (400 dpi)`
- `Detect Frames`
- `Dimensions unknown`
- `Dmin (linear): (r, g, b)`
- `Don't show the guide again`
- `Done — {passed}/{total} adapters succeeded`
- `Draw`
- `Embedded profile`
- `Epson 120 6×4.5 — 4 frames`
- `Epson 120 6×6 — 3 frames`
- `Epson 120 6×7 — 3 frames`
- `Epson 120 6×9 — 2 frames`
- `Epson 35mm strip — lane 1`
- `Epson 35mm strip — lane 2`
- `Epson 4-up mounted slides`
- `Epson Perfection V550 — Ready`
- `Escape`
- `Export Archive`
- `Export the scan`
- `Exposure 1 — 36.5 × 24.0 mm`
- `Exposure Settings`
- `Extra-pass brightness offset`
- `— failed: darktable`
- `Fast (preview mode)`
- `Film profile`
- `Film Type`
- `Fit`
- `Flatbed`
- `Frame the photo`
- `Frames not converted — can't create <folder>: <reason>`
- `G`
- `Generate contact sheet`
- `Grain reduction`
- `grain reduction`
- `Green`
- `Green levels`
- `Guide`
- `Hardness`
- `Heal`
- `Heal sensitivity`
- `Height`
- `ICC profile not assigned: <reason>`
- `In`
- `Inspired by stock characteristics — not manufacturer data`
- `Invert the negative`
- `JPEG Quality`
- `kept from the existing settings`
- `Last capture: <name>`
- `Layout "NAME" deleted.`
- `Layout "NAME" loaded — N exposure boxes (per-exposure settings reset).`
- `Layout "NAME" saved (N exposure boxes).`
- `Layouts:`
- `Levels`
- `levels`
- `Levels — drag the black / mid / white markers`
- `Light S`
- `Linear`
- `Live preview failed: …`
- `Load`
- `Load a preview first — layouts are placed in preview millimetres.`
- `Loading preview…`
- `Lomo 35mm — clean frames`
- `Lomo 35mm — sprockets (full-bleed)`
- `Looking for the scanner…`
- `Luma`
- `M boxes clamped to the scan area`
- `Master`
- `Max retries`
- `Mean RGB: r, g, b`
- `Median-filter strength (0 = off)`
- `Mid gamma`
- `Multi-pass capture`
- `Multi-pass capture (auto-align and merge)`
- `multi-pass exposures were brightness-shifted, auto-aligned and merged in software (pass files kept)`
- `multi-pass needs several captures of the same exposure`
- `multi-sampling needs several captures, and one capture cannot be multi-sampled`
- `Multi-sampling supersedes multi-pass here: N identical passes are aligned and averaged instead of brightness-shifted passes.`
- `N exposures detected — refine the boxes or draw your own`
- `N exposures scanned to …`
- `N files skipped — only .tif/.tiff scans can be opened`
- `Negative Film`
- `Next`
- `No exposures detected (…) — adjust the strip placement so gaps between frames are visible, raise the sensitivity, or draw boxes by hand`
- `No exposures selected — tick at least one exposure (or draw boxes by hand) before scanning.`
- `No exposures were scanned; 3 of 3 exposure(s) failed — exposure 1: The scanner is busy with another scan`
- `No file selected`
- `No saved settings for <name> — using defaults`
- `No scan jobs queued`
- `No scanner detected`
- `Noise reduction by averaging`
- `Noise reduction by averaging N passes: identical passes are aligned and averaged, the noise falls by about √N (about half at 4 passes), and it costs N scanner passes of scan time. Capture stays 8-bit; the align and average are software.`
- `noise reduction: averaged 4 passes`
- `None`
- `None saved — defaults`
- `Not a TIFF scan — only .tif/.tiff files can be opened`
- `Not a TIFF — skipped`
- `Not available in "Scan once, split into exposures" mode — multi-sampling needs several captures, and one capture cannot be multi-sampled.`
- `Nothing to paste — copy settings first`
- `Nothing to save — draw or detect exposure boxes first.`
- `Off`
- `One capture over the area covering all ticked exposures, then cropped per exposure. Scanner brightness/contrast and multi-pass are not applied in this mode.`
- `one capture was split into N files — scanner brightness/contrast and multi-pass were not applied`
- `Open a TIFF to edit it. The original file is never changed.`
- `Open Files…`
- `Original scan unknown`
- `Originals are never modified — this test file is a disposable copy in ~/.cache/densilume/.`
- `Out`
- `Output Bit Depth`
- `Pan`
- `Paste Settings`
- `Pasted {n} setting(s)`
- `per-channel levels`
- `Pick Color`
- `Positive Film`
- `Preset`
- `Preset "{name}": {ok} of {total} files saved`
- `Preset Files`
- `Preset name`
- `Presets`
- `Preview`
- `Preview Quality`
- `Queue complete: X/Y conversions succeeded`
- `Queue every ticked exposure as one scan job for the job manager — nothing is scanned now`
- `Queue failed — …`
- `Queue is empty`
- `R`
- `Radius`
- `Raise local contrast`
- `Raise the contrast in the midtones so texture and detail stand out. Too much of it draws dark halos around strong edges, so ease it back if the edges look ringed.`
- `Raw archive`
- `Raw archives`
- `Ready to export`
- `Recipe files`
- `Red`
- `Red levels`
- `Redo (Ctrl+Shift+Z)`
- `Reduce grain and noise`
- `Refresh`
- `Remove all files from the preset list`
- `Remove dust, scratches and small blemishes from the scan. Work zoomed in so you can see what each repair changes. Repair a large damaged area in small pieces rather than all at once.`
- `Remove job`
- `Remove the highlighted job`
- `Rename…`
- `Repair defects`
- `Reset`
- `Resolution`
- `Retouch`
- `Retry backoff (seconds)`
- `RGB`
- `RGB(r, g, b) at (x mm, y mm)`
- `Run Queue`
- `Run Scan Jobs`
- `Run scan jobs`
- `Run the queued scan jobs`
- `Save`
- `Save as Preset…`
- `Save darktable XMP preset`
- `Save failed: ...`
- `Save to…`
- `Saved settings`
- `Saved settings for <name> could not be read — using defaults`
- `Saved settings for {file} could not be read — starting from defaults`
- `Saved {render_name} and its settings`
- `Saved {render_name} and its settings — {message}`
- `Save…`
- `Scan & Archive`
- `Scan complete: <path> (16 × 16 × 16-bit, upconverted) — 8-bit capture preserved at <capture path> (<size> MiB in <seconds>s)`
- `Scan complete: <path> (<size> MiB in <seconds>s)`
- `Scan failed:`
- `Scan Jobs`
- `Scan jobs failed — {error}`
- `Scan jobs finished — {ok} of {total} exposures scanned`
- `Scan jobs stopped — {ok} of {total} exposures scanned`
- `Scan once, split into exposures`
- `Scan Selected Exposures…`
- `Scan this exposure to save its settings`
- `Scanner check failed`
- `Scanner check failed: no answer after 45 s`
- `Scanner detected but not ready`
- `Scanner ready: <model>`
- `Scanning a preview of the whole platen…`
- `Scanning exposure 2 of 4…`
- `Scanning…`
- `Select an exposure (or add one) to adjust its settings.`
- `Selected for export: <file> (<adapter>)`
- `Selected for export: …`
- `Selected: <file> (<size> MiB) from <original>`
- `Sensitivity`
- `Sensitivity: 50`
- `Set the black point, the white point and the midtones so the photo has a full range. Use the curves when the levels alone cannot give the contrast you want.`
- `Set the crop and rotation so the photo fills the frame. Drag the frame handles to trim away the borders and the film edge. Every later step works inside this crop.`
- `Set the white balance so the film base reads as neutral. Then pick a film look if you want one, or leave it off to keep the colours as scanned.`
- `Settings could not be saved: <reason>`
- `Settings File…`
- `Settings loaded from <name>`
- `settings not saved: <reason>`
- `Settings saved beside <name>`
- `Settings saved beside <name> — kept from the existing settings: <tools>`
- `Shape the tone`
- `Sharpen`
- `Sharpen last, after every other change, so the edges stay clean. Too much sharpening leaves bright halos along high-contrast edges.`
- `Sharpen the image`
- `Show clipping`
- `Skip`
- `Smart Heal`
- `Smooth away film grain and scan noise if they distract from the photo. Keep the strength low, because a strong setting also softens fine detail.`
- `Source`
- `Split`
- `Stacked`
- `Start Scan`
- `Starting Densilume Studio…`
- `Stop`
- `Stop after the exposure in progress (it finishes honestly)`
- `Stop after the file in progress (it finishes honestly)`
- `Stop applying`
- `Stop scan jobs`
- `stopped before the capture started — nothing was scanned`
- `stopped early — the scan in progress was allowed to finish`
- `Stopped — {ok} of {total} files saved; the file already running finished`
- `Stopped — {ran}/{total} adapters ran`
- `Stopping — the scan in progress will finish, then the session ends.`
- `Strong S`
- `Switch to Apply Preset`
- `Switch to Convert`
- `Switch to Scan Jobs`
- `Test Scan`
- `the capture completed and was split into N files`
- `The preset to apply`
- `The scanner is busy with another scan`
- `The scanner is busy — click Refresh when the scan has finished`
- `the settings file this version could not read was kept as <file>`
- `This file has one grey channel, so only the Master curve applies`
- `This file has one grey channel, so only the master levels apply`
- `This step's tools aren't available yet — press Skip`
- `Tick the exposures to scan — each scans to its own file. Click a row to select it for per-exposure settings.`
- `TIFF · RGB`
- `Timeout per adapter`
- `Timeout per adapter (seconds)`
- `Tool:`
- `Transparency Unit`
- `Turn the scanned negative into a positive image. Do this before the balance and tone steps, which expect a positive image.`
- `Ultra (800 dpi)`
- `Undo (Ctrl+Z)`
- `Unreadable — defaults`
- `Unsharp-mask amount (0 = off)`
- `Untouched capture and its settings — no rendered positive`
- `Use as white balance`
- `Use master levels`
- `View:`
- `W × H px`
- `White balance`
- `White point`
- `Width`
- `X position`
- `Y position`
- `{done} of {total} exposures scanned`
- `, {failed} failed`
- `{folder} (raw archive)`
- `; {kept} settings file(s) this version could not read kept`
- `{n} exposure`
- `{n} exposures`
