# GUI redesign wireframes (issue #253, R0-2)

Wireframes for the four workspaces, the Jobs drawer and Preferences, at wide
(1440 × 900) and narrow (640 × 1000, below the 900 px layout breakpoint) sizes,
plus the signature retro-scanner look board. They are drawings only: no app
code is written from this issue.

- Issue: #253 (R0-2) · tracker #251
- Decision record: [`docs/decisions/ADR-0012-gui-redesign.md`](../decisions/ADR-0012-gui-redesign.md)
- Redesign plan and workspace map: [`docs/plans/gui-redesign.md`](../plans/gui-redesign.md)
- Signature tokens and contrast table: [`signature-look-tokens.md`](signature-look-tokens.md)

## Files

| Screen | Wide | Narrow |
|---|---|---|
| Capture at boot — first run (empty state, `Preview`) | [capture-first-run-wide.svg](capture-first-run-wide.svg) | [capture-first-run-narrow.svg](capture-first-run-narrow.svg) |
| Capture at boot — last preview restored (`Preview again`) | [capture-last-preview-wide.svg](capture-last-preview-wide.svg) | [capture-last-preview-narrow.svg](capture-last-preview-narrow.svg) |
| Capture at boot — no scanner (`Plug in a scanner to start scanning`) | [capture-no-scanner-wide.svg](capture-no-scanner-wide.svg) | [capture-no-scanner-narrow.svg](capture-no-scanner-narrow.svg) |
| Library — Browse (click selects, double-click/Enter opens in Develop, `Open in Develop`, `Export Selected`) | [library-browse-wide.svg](library-browse-wide.svg) | [library-browse-narrow.svg](library-browse-narrow.svg) |
| Library — Compare (keyboard-selectable cards, `Open in Develop`, `Export Selected`) | [library-compare-wide.svg](library-compare-wide.svg) | [library-compare-narrow.svg](library-compare-narrow.svg) |
| Develop — picture, filmstrip, tools, recipe toolbar, Retouch and Guide, action bar | [develop-wide.svg](develop-wide.svg) | [develop-narrow.svg](develop-narrow.svg) |
| Develop — Convert panel (converters, frames, recovery, Stop, `Compare Results`) | [develop-convert-wide.svg](develop-convert-wide.svg) | [develop-narrow.svg](develop-narrow.svg) |
| Export — summary, destination, colour profile, options, `Export Archive` | [export-wide.svg](export-wide.svg) | [export-narrow.svg](export-narrow.svg) |
| Jobs drawer — Convert, Apply Preset and Scan Jobs modes | [jobs-drawer-wide.svg](jobs-drawer-wide.svg) | [jobs-drawer-narrow.svg](jobs-drawer-narrow.svg) |
| Preferences — Appearance theme cards, layout options, theme actions | [preferences-wide.svg](preferences-wide.svg) | [preferences-narrow.svg](preferences-narrow.svg) |
| Signature look board — Film Gate (River's name, 2026-12-18; tokens still proposed): header, switcher, bevelled sections, LEDs, readouts, buttons, focus, contrast table | [signature-look-board.svg](signature-look-board.svg) | — |

## Layout notes shown in the drawings

- **Wide (≥ 900 px):** header with the workspace switcher (Capture, Library,
  Develop, Export), `Jobs` button with badge and the main menu (Preferences
  opens from the menu or Ctrl+,); status bar with the scanner LED and job
  progress. Tools sit on the right, filmstrip on
  the left, action bar along the bottom of the content area.
- **Narrow (< 900 px):** the switcher moves to the bottom and the tools become a
  sheet; an item switcher replaces the hidden filmstrip. Every primary action
  stays reachable.
- **Capture at boot (D-boot, D-noscanner):** plain launch opens Capture with the
  preview canvas front and centre. First run shows the empty state and a
  prominent `Preview`; a saved last preview is restored with `Preview again`; no
  scanner shows `Plug in a scanner to start scanning` in the canvas while the
  status-bar LED gives detail and the other workspaces stay usable.
- **No pop-up windows:** the preview, test scan result, Preferences and all
  dialogs render inside the main window (River, 2026-12-21).
- **One scanner user at a time:** while a scan job runs, every action that
  would use the scanner (`Preview again`, `Test Scan`, `Scan Selected
  Exposures…`, `Start Scan`, `Scan & Archive`) is disabled and `Stop` is
  enabled, as the last-preview drawings show.
- **Film base tool:** Capture and Develop show the `Film base` canvas tool on
  the canvas, with a live `Mean RGB` / `Dmin` / pixel-count readout, `Edit box…`
  and `Save darktable XMP preset`; it replaces the Calibration pane.
- **Consistent states:** the Capture first-run drawings have no exposures or
  jobs yet; the no-scanner drawings show the red "No scanner detected" status
  light and every scan action disabled; Export shows only the ready state.
- **Theme names:** the built-in looks use the names River chose on #252 (see
  ADR-0012): Film Gate, Stop Bath, Native, Fair Weather, Wet Floor and Dial-Up.
  The Preferences drawings show all six.
- **Labels:** every primary action uses the label map in
  [`docs/plans/gui-redesign.md`](../plans/gui-redesign.md).

## Before approval (issue #253 tests)

- [ ] every primary action in the workspace map appears in a wireframe
- [ ] the proposed tokens pass the contrast rules (see
      [`signature-look-tokens.md`](signature-look-tokens.md))
- [ ] the boot wireframes cover the three Capture states: first run, last
      preview restored and no scanner
- [ ] (by hand) River's approval is recorded
