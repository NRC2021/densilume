# ADR-0012: GUI redesign: four workspaces, a Jobs drawer and shareable themes

- Status: **Proposed** — awaiting River (product and look) and Luz (architecture) approval
- Date: 2026-12-16
- Deciders: River (CEO, QA), Luz (CSE)
- Supersedes: ADR-0009 decision 1 (the separate Preview window) and the single stylesheet
  from #56. It keeps ADR-0009's honesty rules.
- Related: tracker #251; the redesign plan
  [`docs/plans/gui-redesign.md`](../plans/gui-redesign.md); issues #252–#277

## Context

River's assessment of the app on 2026-12-16: it looks like a basic Linux application when
it should feel like an old scanner application brought into the 2020s. All four areas
need work: the overall look, the layout and navigation, the Preview and Edit windows, and
forms and buttons.

The code inventory of `studio/ui/` backs this up:

- **Shell:** a 200px list sidebar over a plain `Gtk.Stack`. The header bar holds only a
  menu. There is no Preferences window, and nothing adapts to the window size.
- **Panes:** 7 of the 8 are hand-built stacks of `PreferencesGroup`s that do not scroll.
  The main action sits in five different places across the app.
- **Preview window:** a separate window with no title bar or close button.
- **Inconsistent code:** mixed control styles, deprecated dialogs, copy-pasted helpers,
  and colours hard-coded in the drawing widgets.
- **Small bugs and leaks:** small files show as "0 MiB"; developer text is shown to users
  ("(ADR-0006)", "(issue #5)", `options={"xmp_path": …}`); Queue › Convert has no Stop
  button; Compare cannot be used from the keyboard; the dock may show a generic icon;
  scans default to `/tmp`.

## Decision

### Structure and workflow

1. **D1 — Workspace mapping.** Four workspaces, a Jobs drawer and Preferences replace the
   eight-page sidebar and the separate Preview window:
   - **Capture** = Scan + the Preview window + Calibration.
   - **Library** = Library + Compare.
   - **Develop** = Edit + Convert.
   - **Export** = Export.
   - **Jobs drawer** = today's Queue (Convert, Apply Preset and Scan Jobs modes).
   - **Preferences** = Appearance (themes and layout) and the rest of the app's settings.
   This supersedes ADR-0009 decision 1 (the separate Preview window).
2. **D2 — Transition.** The new shell first hosts today's panes unchanged inside their
   new workspaces, so `main` stays usable for QA. Then one workspace changes per PR.
3. **D3 — Frame slots.** Each workspace uses a frame with named slots: canvas, tools,
   filmstrip, actions and info. Main actions live only in the action bar.
4. **D4 — Layout precedence.** The user's settings win over the theme's layout, which
   wins over the defaults.
5. **D5 — Recovery.**
   - A theme that is not built in reverts after 15 seconds unless the user keeps it.
   - `--safe-mode` starts in Native.
   - High contrast means Native unless the theme declares support.
   - With animations turned off, every motion duration is zero.
6. **D6 — User theme storage.** User themes live in
   `~/.config/densilume/themes/<id>/`.
7. **D7 — Settings defaults.** New defaults: `theme_id`, `layout_follow_theme`,
   `layout_overrides`, `capture_output_dir`, and `engines`, which replaces `adapters`
   and `queue_adapters` with a migration.
8. **D8 — Scan destination.** Scans save to a folder, not a file. The default is
   `<Pictures>/Densilume Scans`, and `Save to…` sits beside `Add to Scan Jobs`.
9. **D9 — Conversion flow.** Convert's results go to Library › Compare, and Develop and
   Jobs share one converter selection.
10. **D10 — Shortcuts.**
    - New: Ctrl+1–4 select the workspaces, Ctrl+J opens Jobs, Ctrl+, opens Preferences,
      and F1 or Ctrl+? opens the shortcuts dialog.
    - Changed: Ctrl+W closes the window instead of quitting.
    - Kept: Ctrl+Q, Ctrl+O (now opens into Develop), Ctrl+S, Ctrl+P, Ctrl+E, Ctrl+Z,
      Ctrl+Shift+Z and Esc.
11. **D11 — Labels and assets.**
    - Labels stay the same unless the label map in the redesign plan says otherwise.
    - Built-in assets are original work, licensed GPL-3.0-or-later, and no fonts are
      bundled.
    - User themes declare an SPDX licence.
12. **D-boot — First screen is Capture.** The app opens directly into the Capture
    workspace with the preview canvas front and centre; there is no landing page.
    Capture is the first workspace (Ctrl+1). When a preview was saved from the last
    session it is restored, with a `Preview again` action to replace it; otherwise the
    canvas shows its empty state. The app never opens a separate window: the old
    borderless Preview window is removed, not replaced. D-boot and D1 together supersede
    ADR-0009 decision 1 and give the app its first screen.
13. **D-modular — Panels built for multiple monitors.** The workspace frame slots
    (canvas, tools, filmstrip, actions, info) are built as self-contained panel widgets.
    A future SilverFast-style "float a panel to a second monitor" mode is a designed-for
    capability: this round builds nothing for it, and nothing in this round may block it.
14. **D-noscanner — No scanner available.** When no scanner is available, Capture's
    preview area shows a clear message — "Plug in a scanner to start scanning" — and
    the status-bar scanner light carries the detail. Every other workspace stays fully
    usable.

### Theme file format

A `.densilume-theme` file is a zip; its extension follows the #172 name decision.

| Entry | Required | Notes |
|---|---|---|
| `theme.json` | yes | at most 64 KiB |
| `theme.css` | no | at most 128 KiB, restricted CSS (see the import safety rules) |
| `preview.png` | no | |
| `assets/*.png`, `assets/*.jpg` | no | at most 16 images |

`theme.json` fields:

- `format`: `densilume.theme/1`
- `id`: lowercase, 2–48 characters
- `name`, `version`, `author`, `description`, `licence`
- `scheme`: light, dark or follow-system
- `tokens`
- `layout`
- `supports_high_contrast`

### Token vocabulary and rules

- **Groups:**
  - Surfaces, including `bevel-light` and `bevel-dark`
  - Text, including `link` and `link-visited`
  - Accent and focus
  - Status, plus `led-style`: flat or glow
  - Canvas
  - Plot colours
  - Shape: radius, border width, `bevel`, `gloss`, `elevation`, `texture-chrome`
  - Motion: speeds and easing, plus `led-pulse`
  - Fonts: UI, heading and readout families, font scale, heading weight
- **Rules:**
  - The area around the canvas is neutral grey.
  - Plot red, green and blue stay near their true hues.
  - Text has at least 4.5:1 contrast. Focus rings, borders and status colours have at
    least 3:1 contrast.
  - Status is never shown by colour alone.

### Layout options

| Option | Values |
|---|---|
| `switcher` | header-tabs or sidebar |
| `tool_side` | right or left |
| `tool_style` | accordion or tabs |
| `filmstrip` | bottom, side or hidden |
| `density` | regular, compact or comfortable |

That gives 72 combinations. The header, Jobs button, menu, status bar and action bar are
always present. Below 900 px wide, the switcher moves to the bottom and the tools become
a sheet.

### Import safety rules

1. **Size caps:** whole file ≤ 8 MiB, ≤ 24 entries, each entry ≤ 4 MiB, ≤ 16 MiB in
   total, compression ratio ≤ 50:1.
2. **Refused entries:** absolute paths, `..`, backslashes and NUL characters; names that
   differ only by case; symbolic links and encrypted entries; fonts, SVG and scripts.
3. **Extraction:** into a private temporary folder, then moved into place with an atomic
   rename. Never overwrites.
4. **Images:** opened with Pillow under a pixel cap, re-encoded as PNG, and stripped of
   metadata.
5. **CSS restrictions:** no `@import`, `@font-face` or `!important`; `url()` only as
   `assets/<file>`, pointing at an image in the theme; only allowed properties, so
   opacity, font-size, transform and icon size cannot hide controls; GTK must report zero
   parse errors.
6. **Text fields** are shown as plain text, never as markup.
7. **Failures** never raise; the current look stays.
8. **No network access, and nothing in a theme is ever executed.**

### Platform and drawing

- **Minimum platform:** libadwaita ≥ 1.9 and GTK ≥ 4.22 (Ubuntu 26.04).
- **Drawn widgets:** one `Tokens` object that runs without GTK is the only source of
  colours. It supplies `Gdk.RGBA` values and a `tokens-changed` signal, and drawn
  widgets never read colours back from CSS.

### Built-in themes

Proposed names. Final after a name-collision search, as ADR-0010 did for the app name.
The earlier proposal "Lamphouse" was dropped on 2026-12-16 after a collision search
found unrelated apps using that name; the signature theme is proposed as **Darkroom**.

| Look | Proposed name | Layout |
|---|---|---|
| Signature retro-scanner look (first-run default) | **Darkroom** | Signature layout: header tabs, tools on the right, accordion panels |
| Neutral dark studio | **Neutral Density** | Header tabs, tools on the right, accordion panels |
| Native light/dark | **Native** | System defaults |
| Glossy glass and sky | **Fair Weather** | Theme's own layout |
| Glossy 2000s web | **Wet Floor** | Theme's own layout |
| 90s web page | **Dial-Up** | Sidebar switcher, tabs, compact density |

These avoid third-party trademarks: "Frutiger" and "Aero", plus "Aqua", "GNOME" and
"Adwaita". Descriptions may still name the era, for example "in the spirit of mid-2000s
glossy desktops".

**More themes to come later.** On 2026-12-16 River asked for a darkroom-themed look and
a 90s film-scanner-software look (in the spirit of that era's scanner software, described
by era and feel, never by a brand name), and noted that more themes are to come later.
The theme engine (R1-3) and theme files (R4-5) are built so more built-in themes can be
added as follow-up issues without changing the shell or the theme format.

## Consequences

**Positive:**

- one first screen that is the scanner preview, as photographers expect from scanner
  software;
- four workspaces that follow the scanning-to-export journey;
- one consistent set of controls, feedback and shortcuts;
- themes users can share, with safe import and live switching;
- layout options that stay reachable at every size;
- self-contained panel slots leave the door open for multi-monitor panels later.

**Negative:**

- the separate Preview window and the eight-page sidebar are removed;
- the redesign is large (27 issues in the tracker, #251) and blocks the next release;
- the theme system adds validation, fallback and contrast rules to maintain.

**Unchanged:**

- every hard constraint in `AGENTS.md`;
- originals are never modified; labels stay honest; no trademarked names;
- the honesty rules of ADR-0006 and ADR-0009;
- the adapter manifest requirement of ADR-0005.

## Approvals

This record is proposed. It is accepted when both approvals are recorded here, as issue
#252 requires:

- **River (product and look):** ____________________  Date: __________
- **Luz (architecture):** ____________________  Date: __________
