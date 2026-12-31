# GUI redesign wireframes (issues #253 and #405)

Wireframes for the four workspaces, the Jobs drawer and Preferences, plus the
signature retro-scanner look board. They are drawings only: no app code is written
from these issues.

#253 (R0-2) drew every screen at wide (1440 × 900) and narrow (640 × 1000) sizes.
#405 redrew the screens that River's layout decisions of 2026-12-21 change (ADR-0012,
decisions 16–21) at two new sizes, and updated the narrow drawings where the same
controls appear:

| Size | Pixels | Drawn for |
|---|---|---|
| Laptop | 1366 × 768 | Capture (three boot states), Develop, Develop's Convert panel, Jobs drawer, Export (#405) |
| Monitor | 2560 × 1440 | the same seven screens (#405) |
| Wide | 1440 × 900 | Library Browse, Library Compare, Preferences (#253; these screens didn't change) |
| Narrow | 640 × 1000 | every screen, below the 900 px layout breakpoint (#253, updated by #405) |

The files follow one pattern: `<screen>-<size>.svg`, where the size is `laptop`,
`monitor`, `wide` or `narrow`. The seven 1440 × 900 drawings that #405 replaced were
removed, so each screen has exactly one current drawing per size.

- Issues: #253 (R0-2) and #405 (R0) · tracker #251
- Decision record: [`docs/decisions/ADR-0012-gui-redesign.md`](../decisions/ADR-0012-gui-redesign.md)
- Redesign plan, workspace map and label map: [`docs/plans/gui-redesign.md`](../plans/gui-redesign.md)
- Signature tokens and contrast table: [`signature-look-tokens.md`](signature-look-tokens.md)
  (unchanged by #405)

## Files

| Screen | Laptop (1366 × 768) | Monitor (2560 × 1440) | Narrow (640 × 1000) |
|---|---|---|---|
| Capture at boot — first run (empty state, `Preview`) | [capture-first-run-laptop.svg](capture-first-run-laptop.svg) | [capture-first-run-monitor.svg](capture-first-run-monitor.svg) | [capture-first-run-narrow.svg](capture-first-run-narrow.svg) |
| Capture at boot — last preview restored (`Preview again`, `Develop these frames`) | [capture-last-preview-laptop.svg](capture-last-preview-laptop.svg) | [capture-last-preview-monitor.svg](capture-last-preview-monitor.svg) | [capture-last-preview-narrow.svg](capture-last-preview-narrow.svg) |
| Capture at boot — no scanner (`Plug in a scanner to start scanning`) | [capture-no-scanner-laptop.svg](capture-no-scanner-laptop.svg) | [capture-no-scanner-monitor.svg](capture-no-scanner-monitor.svg) | [capture-no-scanner-narrow.svg](capture-no-scanner-narrow.svg) |
| Develop — picture, filmstrip, Adjustments with `Reset all`, Retouch, Guide, Split, live readout, action bar | [develop-laptop.svg](develop-laptop.svg) | [develop-monitor.svg](develop-monitor.svg) | [develop-narrow.svg](develop-narrow.svg) |
| Develop — Convert panel (converters, frames, recovery, Stop, `Compare Results`) | [develop-convert-laptop.svg](develop-convert-laptop.svg) | [develop-convert-monitor.svg](develop-convert-monitor.svg) | [develop-narrow.svg](develop-narrow.svg) |
| Jobs drawer — the whole-roll run, plus the Convert, Apply Preset and Scan Jobs modes | [jobs-drawer-laptop.svg](jobs-drawer-laptop.svg) | [jobs-drawer-monitor.svg](jobs-drawer-monitor.svg) | [jobs-drawer-narrow.svg](jobs-drawer-narrow.svg) |
| Export — Develop's results with their originals, roll export, destination, colour profile, options, `Export Archive` | [export-laptop.svg](export-laptop.svg) | [export-monitor.svg](export-monitor.svg) | [export-narrow.svg](export-narrow.svg) |

| Screen | Wide (1440 × 900) | Narrow (640 × 1000) |
|---|---|---|
| Library — Browse (click selects, double-click/Enter opens in Develop, `Open in Develop`, `Export Selected`) | [library-browse-wide.svg](library-browse-wide.svg) | [library-browse-narrow.svg](library-browse-narrow.svg) |
| Library — Compare (keyboard-selectable cards, `Open in Develop`, `Export Selected`) | [library-compare-wide.svg](library-compare-wide.svg) | [library-compare-narrow.svg](library-compare-narrow.svg) |
| Preferences — Appearance theme cards, layout options, theme actions | [preferences-wide.svg](preferences-wide.svg) | [preferences-narrow.svg](preferences-narrow.svg) |
| Signature look board — Film Gate (River's name, 2026-12-18; look approved by River, 2026-12-21): header, switcher, bevelled sections, LEDs, readouts, buttons, focus, contrast table | [signature-look-board.svg](signature-look-board.svg) | — |

## How to read the drawings

- Upright black text is text the app shows. **Grey italic text is a note about the
  drawing**, not app text.
- A dashed outline means the control is disabled in that state. A blue fill means it
  is the active choice.
- `↺` beside a value is that value's own reset (tooltip `Reset to default`).
- The drawings use the plain wireframe colours. The Film Gate tokens in
  [`signature-look-tokens.md`](signature-look-tokens.md) are unchanged.

## Layout notes shown in the drawings

### D-scale: one layout for a laptop and a large monitor (#405)

- **Divider:** every workspace has a draggable divider between the picture and the
  tools. The app remembers where you left it, per workspace (a new setting; see
  ADR-0012 D7).
- **Laptop (1366 × 768):** the tools panel scrolls on its own and its sections fold
  away. The laptop drawings show it part-way down, with most sections folded and a
  scroll bar; a note at the bottom names the sections below the fold. Capture's
  Adjustments are the same tool sections as Develop's, so the Capture laptop drawings
  point to [develop-laptop.svg](develop-laptop.svg) for the rest of them. The canvas
  toolbars wrap onto a second (or third) row instead of making the window wider.
- **Monitor (2560 × 1440):** the picture grows to use the extra room, the toolbars fit
  on one row, and the tools panel shows every section without scrolling. Each section
  still folds.
- **Narrow (640 × 1000):** below about 900 px wide the switcher moves to the bottom and
  the tools become a sheet; an item switcher replaces the hidden filmstrip. Every
  primary action stays reachable.
- A hidden workspace never sets the window's minimum size, and the window never opens
  taller than the screen. Today's layout gets the same two fixes as bugs: #406 for the
  window size and #407 for scrolling (River's decision 3).

### D-control: you are in control of every adjustment (#405)

- Every adjustment has a slider, a typed value and its own `↺` reset; the Adjustments
  header has `Reset all` (one undo step) in Capture and Develop.
- `Undo (Ctrl+Z)` and `Redo (Ctrl+Shift+Z)` sit in the canvas toolbar, in the same place
  in Capture and Develop. In Capture they go back through one history for the whole
  preview, every exposure's settings and boxes in the order they changed, and Undo
  selects the exposure it changed (#409; ADR-0012 D10).
- Before, After and Split are in both canvas toolbars, and `\` flips Before/After in both
  workspaces.
- Both workspaces show the live colour readout under the pointer,
  `RGB(r, g, b) at (x mm, y mm)`, and both have `Pick Color` (Capture in the canvas
  toolbar, Develop in the White balance section).
- The active tool is always highlighted: `Draw` in the Capture drawings, and the chosen
  Retouch brush (`Off`) in Develop.

### The flow and the roll (#405)

- **`Develop these frames`** in Capture's action bar opens the new frames in Develop,
  and Capture stays on the strip (River's decision 4, #261, #408). Develop's filmstrip
  shows them.
- **Saving in Develop** replaces the frame's one finished file (River's decision 1). The
  button is `Save Picture`, the name River chose on 2026-12-27 in the review of #405's
  pull request (it was `Save Edited Copy`; see the label map).
- **Export** shows Develop's results with the capture each was made from, archived byte
  for byte as the original (#410). `Selected frames` and `Whole roll` choose between the
  frames selected in Develop and every finished picture on the roll (#411).
- **Jobs › `Whole Roll`** is the whole-roll run: detect or lay out, scan, convert with
  the roll's film-base lock, optionally Auto, then export, with progress by frame and a
  Stop that takes effect between frames (D-roll, #412).
- `Whole Roll`, `Run Whole Roll`, `Auto on every frame`, `Frame {n} of {total}: {step}`,
  `Selected frames` and `Whole roll` are proposals in the label map. The issue that
  builds each control settles its text.

### Unchanged from #253

- **Header and status bar:** the workspace switcher (Capture, Library, Develop, Export),
  the `Jobs` button with its badge and the main menu (Preferences opens from the menu or
  Ctrl+,); the status bar has the scanner light and job progress. Tools sit on the right,
  the filmstrip on the left, the action bar along the bottom of the content area.
- **Capture at boot (D-boot, D-noscanner):** plain launch opens Capture with the preview
  canvas front and centre. First run shows the empty state and a prominent `Preview`; a
  saved last preview is restored with `Preview again`; no scanner shows `Plug in a
  scanner to start scanning` in the canvas while the status-bar light gives detail and
  the other workspaces stay usable.
- **No pop-up windows:** the preview, test scan result, Preferences and all dialogs
  render inside the main window (River, 2026-12-21).
- **One scanner user at a time:** while a scan job runs, every action that would use the
  scanner (`Preview again`, `Test Scan`, `Scan Selected Exposures…`, `Start Scan`,
  `Scan & Archive`) is disabled and `Stop` is enabled, as the last-preview drawings show.
- **Film base tool:** Capture and Develop show the `Film base` canvas tool on the canvas,
  with a live `Mean RGB` / `Dmin` / pixel-count readout, `Edit box…` and `Save darktable
  XMP preset`; it replaces the Calibration pane.
- **Consistent states:** the Capture first-run drawings have no exposures or jobs yet;
  the no-scanner drawings show the red "No scanner detected" status light and every scan
  action disabled; Export shows only the ready state.
- **Theme names:** the built-in looks use the names River chose on #252 (see ADR-0012):
  Film Gate, Stop Bath, Native, Fair Weather, Wet Floor and Dial-Up. The Preferences
  drawings show all six.
- **Labels:** every control uses a label from the label map in
  [`docs/plans/gui-redesign.md`](../plans/gui-redesign.md) or from the user manual.

## Issue #253 tests

- [x] every primary action in the workspace map appears in a wireframe
- [x] the tokens pass the contrast rules (see
      [`signature-look-tokens.md`](signature-look-tokens.md))
- [x] the boot wireframes cover the three Capture states: first run, last
      preview restored and no scanner
- [x] (by hand) River's approval is recorded
