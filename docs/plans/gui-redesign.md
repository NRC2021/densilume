# GUI redesign plan: workspace map and label map

- Issue: #252 (R0-1) · tracker #251
- Decision record: [`docs/decisions/ADR-0012-gui-redesign.md`](../decisions/ADR-0012-gui-redesign.md)
- Date: 2026-12-16
- Status: Proposed — awaiting River (product and look) and Luz (architecture)

This plan maps every control in today's eight panes and two windows (the main window
and the Preview window) to its new home in the redesign, and keeps the user-facing
labels stable unless the label map says otherwise. Source: `studio/ui/` and
`docs/USER_MANUAL.md` as of `main` on 2026-12-16.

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
| Shortcut handling (Ctrl+1…8 pane switching, Ctrl+O/S/P/E/Z, Ctrl+Shift+Z) | D10 shortcut map | Ctrl+1–4 workspaces; Ctrl+J Jobs; Ctrl+, Preferences; F1/Ctrl+? shortcuts; Ctrl+W closes window; Ctrl+O/S/P/E/Z/Shift+Z/Esc kept. |
| Keyboard shortcuts help text | Shortcuts dialog (F1 or Ctrl+?) | Lists every key, no duplicate binding. |
| Toast overlay | Toast overlay | Unchanged; one shared feedback style (R1-2). |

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
| Tool: Draw / Pan / Pick Color | Capture › canvas toolbar | Unchanged labels. |
| Pick Color readout "—" and RGB/mm position | Capture › canvas status line | Unchanged. |
| Use as white balance | Capture › canvas toolbar (Pick Color tool) | Unchanged. |
| Zoom out, Zoom in, Fit, 100% | Capture › canvas toolbar | Unchanged. |
| View: Before / After | Capture › canvas toolbar | Unchanged. |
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
| Saved settings row | Capture › Exposure Settings | Unchanged. |
| Save Settings to Capture | Capture › Exposure Settings | Unchanged. |
| Load Settings from Capture… | Capture › Exposure Settings | Unchanged. |
| Scan once, split into exposures | Capture › tools panel | Unchanged. |
| Test Scan | Capture › action bar | Result shows inside Capture (R3-1). |
| Scan Selected Exposures… | Capture › action bar | Unchanged. |
| Stop | Capture › action bar | Unchanged wording. |
| Convert with: | Capture › action bar | Moved into the action bar's conversion selector. |
| Scan & Archive | Capture › action bar | Unchanged. |
| Add to Scan Jobs | Capture › action bar | `Save to…` sits beside it; unchanged label. |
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
| Save as Preset group | `Film base` panel | Unchanged. |
| Save darktable XMP preset | `Film base` panel | Unchanged label; uses the box measurement (also per-roll base lock from #89). |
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
| Canvas view toolbar: Fit, 1:1 (tooltip), Zoom in, Zoom out, Before/After toggles | Develop › canvas toolbar / header | Unchanged labels and tooltips. |
| Canvas header slot (Retouch and Guide) | Develop › canvas header | Unchanged position in the canvas header. |
| Adjustments group | Develop › tools panel | Shown as accordion or tabs (R2-2); tool API unchanged. |
| Levels tool: Channel:, Stacked, Show clipping, Use master levels, Levels — drag…, per-channel levels, In/Out | Develop › tools panel › Levels | Unchanged labels. |
| Curves tool: Channel, Preset, curve editor, In, Out | Develop › tools panel › Curves | Unchanged. |
| Film profile row + description | Develop › tools panel › Film profile | Unchanged. |
| Sharpen row / amount | Develop › tools panel › Sharpen | Unchanged. |
| Grain reduction row / strength | Develop › tools panel › Grain reduction | Unchanged. |
| Smart Heal switch, Heal sensitivity, note | Develop › tools panel › Smart Heal | Unchanged. |
| White balance row, Reset button, pick hint | Develop › tools panel › White balance | Unchanged. |
| Recipe toolbar: Copy Settings, Copy Selected Settings…, Paste Settings | Develop › recipe toolbar | Unchanged. |
| Presets menu: Copy, Save as Preset…, Delete Preset… | Develop › recipe toolbar | Unchanged. |
| Preset name entry, Save, Cancel, Delete | Develop › recipe toolbar dialog | Unchanged; uses Adw.AlertDialog. |
| Retouch group: Off, Clone, Heal, Radius, Hardness | Develop › canvas header | Unchanged. |
| Guide group: Guide, Back, Skip, Next, Don't show the guide again | Develop › canvas header | Unchanged. |
| Undo (Ctrl+Z), Redo (Ctrl+Shift+Z) | Develop › action bar / canvas header | Unchanged. |
| Save Edited Copy | Develop › action bar | Unchanged. |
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
| Frames group: Detect frames, Frames selected for conversion, Convert Selected Frames, Convert this frame, Edit | Develop › Convert panel › Frames | Unchanged labels (`Edit` → `Open in Develop` where it opens outputs). |
| Convert button / "Convert this frame" | Develop › Convert panel | Unchanged. |
| Recovery group: Max retries, Retry backoff (seconds), Timeout per adapter (seconds) | Develop › Convert panel › Recovery | Unchanged. |
| Results group, no-results empty state | Develop › Convert panel › Results | Shows only this run. |
| New: Compare Results | Develop › Convert panel results | Opens the results in Library › Compare. |
| New: Stop | Develop › Convert panel | Stops between converters with honest wording. |

### 9. Queue pane (today) → Jobs drawer

| Today's control | New home | Notes |
|---|---|---|
| Pane heading "Queue" | Jobs drawer header | Renamed `Jobs`; opens from any workspace (Ctrl+J). |
| Mode selector / three modes: Scan Files, Preset Files, Scan Jobs | Jobs drawer modes: Convert, Apply Preset, Scan Jobs | Chosen mode is remembered. |
| Scan Files group: Add Files…, Clear Queue, Batch files list | Jobs › Convert | Unchanged labels. |
| Adapters group | Jobs › Convert | Shared converter selection with Develop. |
| Run Queue | Jobs › Convert | Unchanged. |
| Stop (Apply Preset mode only today) | Jobs › Convert, Apply Preset and Scan Jobs | Stop added to Convert (R3-7). |
| Preset Files group: Add files (preset), Remove all files from the preset list, Preset combo, Choose a settings file, Apply Preset | Jobs › Apply Preset | Unchanged. |
| Scan jobs view: No scan jobs queued, Remove, Run Scan Jobs, Stop | Jobs › Scan Jobs | Unchanged labels; Run the queued scan jobs. |
| Empty states ("Queue is empty", others) | Jobs drawer | Unchanged wording. |
| New: Jobs button badge and status-bar progress | Header and status bar | Badge counts active jobs; progress shows while drawer is closed. |

### 10. Export pane (today) → Export workspace

| Today's control | New home | Notes |
|---|---|---|
| Pane heading "Export" | Export workspace header | Unchanged. |
| Ready for Export group | Export › summary slot | Unchanged. |
| Output Directory row / Choose destination… / Not selected | Export › destination slot | Unchanged. |
| Color Profile group / Embedded profile / Custom profile file | Export › colour profile slot | Unchanged. |
| Options group / Raw archive / Generate contact sheet | Export › options slot | Unchanged. |
| Contact Sheet group / JPEG Quality | Export › contact sheet slot | Unchanged. |
| Export Archive button | Export › action bar | Unchanged (Ctrl+E from any workspace). |
| Empty states: Nothing to export yet; Ready to export; No positive selected | Export › summary / disabled action reason | Unchanged; disabled Export names what's missing. |
| File sizes | Export › summary | One shared formatter: 300 KiB, 1.5 MiB, 2.0 GiB (never "0 MiB"). |

## Label map

Labels stay the same unless listed under **Changed** or **New** (D11). Messages and
tooltips quoted in the manual are included here as unchanged, so the check that every
manual-quoted label still exists can start from this map.

### Changed labels

| Old label | New label | Where |
|---|---|---|
| Scan (pane heading) | Capture | Workspace switcher and header |
| Edit (pane heading) | Develop | Workspace switcher and header |
| Queue (pane heading) | Jobs | Header button and drawer |
| Open in Edit | Open in Develop | Library, Compare, Convert panel |
| Edit Selected Output | Open in Develop | Library › Compare |
| Measure Dmin | Film base | Canvas tool name; readout keeps `Measured Dmin` |
| Save as Preset (Calibration group) | Save darktable XMP preset (in `Film base` panel) | Calibration controls move into the Film base tool |

### New labels

| Label | Where |
|---|---|
| Capture | Workspace switcher |
| Library | Workspace switcher |
| Develop | Workspace switcher |
| Export | Workspace switcher |
| Jobs | Header button and drawer |
| Preferences | Main menu and window title |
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
| Darkroom (proposed name; final after collision search) | Signature built-in theme |
| Neutral Density (proposed) | Built-in theme |
| Native (proposed) | Built-in theme |
| Fair Weather (proposed) | Built-in theme |
| Wet Floor (proposed) | Built-in theme |
| Dial-Up (proposed) | Built-in theme |

### Unchanged labels quoted in the user manual

Labels listed here keep their exact current text (old label = new label). Dynamic
messages with placeholders are listed with their template text.

- `+ Add Exposure`
- `100%`
- `Add Files…`
- `Add to Scan Jobs`
- `Adjustments`
- `After`
- `Apply Preset`
- `Apply Preset to All Files…`
- `Approximate preview; the final render runs at full resolution.`
- `Back`
- `Batch name (optional)`
- `Before`
- `Brightness`
- `Channel`
- `Channel:`
- `Checking…`
- `Choose a settings file`
- `Choose destination…`
- `Clear Queue`
- `Clone`
- `Contrast`
- `Convert`
- `Copy`
- `Copy Selected Settings…`
- `Copy Settings`
- `Could not save: {message}`
- `Ctrl+click to set the clone source first`
- `Delete`
- `Detect Frames`
- `Dimensions unknown`
- `Don't show the guide again`
- `Edit`
- `Embedded profile`
- `Epson Perfection V550 — Ready`
- `Export Archive`
- `Exposure Settings`
- `Extra-pass brightness offset`
- `Film Type`
- `Film profile`
- `Fit`
- `Generate contact sheet`
- `Grain reduction`
- `Guide`
- `Hardness`
- `Heal`
- `Heal sensitivity`
- `In`
- `JPEG Quality`
- `Layouts:`
- `Levels — drag the black / mid / white markers`
- `Load`
- `Load Settings from Capture…`
- `Loading preview…`
- `Max retries`
- `Median-filter strength (0 = off)`
- `Multi-pass capture (auto-align and merge)`
- `Next`
- `No file selected`
- `No scanner detected`
- `Noise reduction by averaging`
- `None saved — defaults`
- `Not a TIFF scan — only .tif/.tiff files can be opened`
- `Nothing to paste — copy settings first`
- `Off`
- `Open Files…`
- `Open a TIFF to edit it. The original file is never changed.`
- `Out`
- `Pick Color`
- `Output Bit Depth`
- `Paste Settings`
- `Preset`
- `Preset "{name}": {ok} of {total} files saved`
- `Preset Files`
- `Preset name`
- `Presets`
- `Preview`
- `Preview Quality`
- `Radius`
- `Raw archive`
- `Redo (Ctrl+Shift+Z)`
- `Refresh`
- `Remove all files from the preset list`
- `Rename…`
- `Reset`
- `Resolution`
- `Retouch`
- `Retry backoff (seconds)`
- `Run Queue`
- `Run Scan Jobs`
- `Run the queued scan jobs`
- `Save`
- `Save Edited Copy`
- `Save Settings to Capture`
- `Save as Preset…`
- `Save darktable XMP preset`
- `Save to…`
- `Saved settings`
- `Saved {render_name} and its settings`
- `Save…`
- `Scan & Archive`
- `Scan Selected Exposures…`
- `Scan once, split into exposures`
- `Scan this exposure to save its settings`
- `Scanner check failed`
- `Scanner detected but not ready`
- `Sensitivity: 50`
- `Settings File…`
- `Sharpen`
- `Show clipping`
- `Skip`
- `Smart Heal`
- `Source`
- `Split`
- `Stacked`
- `Start Scan`
- `Stop`
- `Stop after the file in progress (it finishes honestly)`
- `Test Scan`
- `The preset to apply`
- `The scanner is busy — click Refresh when the scan has finished`
- `This step's tools aren't available yet — press Skip`
- `Timeout per adapter (seconds)`
- `Tool:`
- `Undo (Ctrl+Z)`
- `Unreadable — defaults`
- `Unsharp-mask amount (0 = off)`
- `Untouched capture and its settings — no rendered positive`
- `Use as white balance`
- `Use master levels`
- `View:`
- `White balance`
- `levels`
- `per-channel levels`
