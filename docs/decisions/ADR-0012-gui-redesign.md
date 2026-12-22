# ADR-0012: GUI redesign: four workspaces, a Jobs drawer and shareable themes

- Status: **ACCEPTED**. Approved by River (product and look) on 2026-12-21 —
  the four workspaces, the boot rule, the theme names and the Film Gate look,
  recorded on #253
  (https://github.com/NRC2021/densilume/issues/253#issuecomment-7935386398) —
  and by Luz (architecture) on 2026-12-22, in the review of PR #278.
  Implementation is authorized.
- Date: 2026-12-16; revised 2026-12-18 after review (theme name, shortcuts, safety rules);
  revised 2026-12-19 (theme names chosen after a recorded name search, label map completed);
  revised 2026-12-21 (Preferences inside the main window; D11 rules); accepted 2026-12-22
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
- **Panes:** 7 of the 8 are hand-built stacks of `PreferencesGroup`s without a page-level
  scroll; only the file lists in Queue, Library and Compare scroll on their own.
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
    - New: Ctrl+1–4 select the workspaces; Ctrl+J opens and closes Jobs; Ctrl+, opens
      Preferences; Ctrl+? opens the shortcuts dialog.
    - Changed: Ctrl+O opens files into Develop (was the Convert pane); Ctrl+3 switches to
      Develop (was Convert); Ctrl+4 switches to Export (was Compare); Ctrl+1–2 keep
      their keys with the new names Capture (was Scan) and Library; Ctrl+5–8 are freed
      (they used to switch to Export, Queue, Calibration and Edit); Ctrl+W closes the
      window instead of quitting; Ctrl+Z and Ctrl+Shift+Z say "in Develop" (was "in the
      Edit pane").
    - Kept: Ctrl+Q, Ctrl+S, Ctrl+P, Ctrl+E, Esc, F1 (it already opened the shortcuts
      dialog; it stays), Ctrl+click (clone source) and the `\` key in Capture's canvas
      (flips Before/After; from Split it goes to Before).
11. **D11 — Labels and assets.**
    - Labels stay the same unless the label map in the redesign plan says otherwise.
      The map is a snapshot of the user manual at `main` commit `c358f68`
      (2026-12-21). Labels added after it stay unchanged, unless the next rule applies.
    - Any string that names a removed pane or window is reworded to name its new home,
      whether or not the label map lists it ("see the Scan pane" → "see Capture").
    - "Capture" names only the workspace. The two buttons that used it for the scanned
      file become `Save Settings to Scan File` and `Load Settings from Scan File…`
      (River, 2026-12-21).
    - Built-in assets are original work, licensed GPL-3.0-or-later, and no fonts are
      bundled.
    - User themes declare an SPDX licence.
12. **D-boot — First screen is Capture.** On a plain launch the app opens directly
    into the Capture workspace with the preview canvas front and centre; there is no
    landing page. Capture is the first workspace (Ctrl+1). When a preview was saved from
    the last session it is restored, with a `Preview again` action to replace it;
    otherwise the canvas shows its empty state. There is no separate preview window and
    no pop-out for the preview or a test scan: the old borderless Preview window is
    removed, not replaced. Preferences also opens inside the main window (from the main
    menu or Ctrl+,), so the app has no separate windows at all (River, 2026-12-21). D-boot and D1 together supersede ADR-0009 decision 1 and give the
    app its first screen.
13. **D-openwith — Opening files from the file manager ("Open With").** One TIFF opens
    in Develop; several TIFFs go to Jobs; anything that is not a TIFF still shows the
    skip toast from #14. This moves the old Convert/Queue routing in R2-1.
14. **D-modular — Panels built for multiple monitors.** The workspace frame slots
    (canvas, tools, filmstrip, actions, info) are built as self-contained panel widgets.
    A future SilverFast-style "float a panel to a second monitor" mode is a designed-for
    capability: this round builds nothing for it, and nothing in this round may block it.
15. **D-noscanner — No scanner available.** When no scanner is available, Capture's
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
- `id`: lowercase, 2–48 characters; the whole id must match `[a-z0-9][a-z0-9-]{1,47}`,
  with nothing before or after it (no path separators, dots, spaces or a trailing
  newline); the built-in ids `native`, `film-gate`, `stop-bath`, `fair-weather`,
  `wet-floor` and `dial-up` are reserved, along with `amber-lamp`, the name of the planned
  later look, and an import can never replace Native, the fallback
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
   rename. Never overwrites an existing theme except through the user's confirmed
   `Replace` when an imported theme id already exists; the other choice is `Keep Both`.
4. **Images:** opened with Pillow under a pixel cap, re-encoded in their own format
   (PNG stays PNG, JPEG stays JPEG) with metadata stripped, so CSS `url()` references
   keep working. A re-encoded image that exceeds the 4 MiB per-entry cap (or pushes the
   theme past the 16 MiB total) is refused with that reason instead of being written.
5. **CSS restrictions:** no `@import`, `@font-face`, `@define-color` or `!important`;
   theme CSS may use token colours only (`@ds_*` token variables, optionally inside
   `alpha()`), never literal hex, rgb/rgba, hsl/hsla or named colours, so theme CSS
   cannot bypass the contrast rules; `url()` only as `assets/<file>`, pointing at an
   image in the theme; only allowed properties, so opacity, font-size, transform and
   icon size cannot hide controls; GTK must report zero parse errors.
6. **Text fields** are shown as plain text, never as markup.
7. **Failures** never raise; the current look stays.
8. **No network access, and nothing in a theme is ever executed.**

### Platform and drawing

- **Minimum platform:** libadwaita ≥ 1.9 and GTK ≥ 4.22 (Ubuntu 26.04).
- **Drawn widgets:** the GTK-free theme model in `studio/theme.py` (its `Tokens`
  view) is the only source of colour values; drawn widgets never read colours back
  from CSS. The GTK theme manager owns the single style provider, the `Gdk.RGBA`
  conversion and the `tokens-changed` signal; the plain model imports no GTK.

### Built-in themes

The names were checked the way ADR-0010 checked the app name, and River chose them on
2026-12-18 and 2026-12-19.

**Name search (2026-12-19).** Where it looked:

- GitHub repository names (`gh api search/repositories`, name match; for the
  photo-related count, the name plus the word "photo").
- PyPI (a lookup of the project of that name).
- Flathub (its search API).
- The web (a US-only search), for photo, scanning and imaging products, apps, packages and
  desktop themes.

Trademark registries were not searched, and none of this is legal clearance.

| Name | GitHub | PyPI | Flathub | Web: photo, scanning and imaging products, desktop themes | Result |
|---|---|---|---|---|---|
| Darkroom | 1,094 repos; 17 more with "photo" | `darkroom` exists | no app of that name | The established Darkroom: Photo & Video Editor (Bergen Co., iPhone, iPad and Mac, 2015; Apple Design Award 2020); darktable, which this app wraps, calls its editing view "darkroom" | **Ruled out** |
| Neutral Density | 21 | `neutral-density` exists | none | Photo apps already named for the ND filter: Neutral Density Calculator, ND Filter Calc, ND Slow Shutter, AutoND. No theme or editor | **Replaced** by Stop Bath |
| Film Gate | 5 | none | none | No product of that name. "Film gate" is a plain term for the film aperture of a scanner, projector or camera | **Kept**; River's choice, 2026-12-18 |
| Native | many (a common word) | none | none | No GTK theme, photo app or scanner program found | **Kept**; the neutral system look |
| Fair Weather | 79 | none | none | No theme, photo or imaging product | **Kept** |
| Wet Floor | 17 | none | none | No theme, photo or imaging product | **Kept** |
| Dial-Up | 228 | none | none | No theme, photo or scanner product | **Kept** |

Earlier on 2026-12-18, "Lamphouse" was dropped (an unrelated Plex dashboard app and a
film-grain tool with that name) and so was "Safelight" (an open-source RAW editor uses
Library and Develop modules under that name; an iPad app, Safelight – Film Photo
Scanner, also exists).

**Replacements for Neutral Density that were checked** (2026-12-19):

| Candidate | What turned up | River's choice |
|---|---|---|
| Stop Bath | 4 unrelated GitHub repos, no photo app, nothing on PyPI, Flathub or the web | **Chosen** for the neutral dark studio look |
| Grey Card | A small Rust "Greycard" project on SourceForge; iOS colour-card apps (ColorCard Pro, Exp3rt Gray Card) | Not chosen |
| Contact Sheet | 9 small photo repos; gThumb had a contact-sheet feature | Not chosen |
| Light Table | A Linux RAW editor, LightTable, ships as a snap; Photographers Light Table is an iOS app | Not usable |

**The later darkroom-inspired look** is called **Amber Lamp** (2026-12-19 choice): 9
unrelated GitHub repos and nothing on PyPI, Flathub or the web. Luz's re-check on
2026-12-21 found one near-miss, a 2019 Thunderbird theme called "Amber Lamps" with no
users; it is not a conflict. "Red Lamp" was also clean, and River picked Amber Lamp. It is not built this round (see below).

| Look | Name | Layout |
|---|---|---|
| Signature retro-scanner look (first-run default) | **Film Gate** | Signature layout: header tabs, tools on the right, accordion panels |
| Neutral dark studio | **Stop Bath** | Header tabs, tools on the right, accordion panels |
| Native light/dark | **Native** | System defaults |
| Glossy glass and sky | **Fair Weather** | Theme's own layout |
| Glossy 2000s web | **Wet Floor** | Theme's own layout |
| 90s web page | **Dial-Up** | Sidebar switcher, tabs, compact density |

These avoid third-party trademarks: "Frutiger" and "Aero", plus "Aqua", "GNOME" and
"Adwaita". Descriptions may still name the era, for example "in the spirit of mid-2000s
glossy desktops".

**More themes to come later.** On 2026-12-16 River asked for a darkroom-inspired look
(**Amber Lamp**) and a 90s film-scanner-software look (in the spirit of that era's
scanner software, described by era and feel, never by a brand name), and noted that more
themes are to come later.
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
- the redesign is large (tracker #251 and its 26 child issues) and blocks the next release;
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

The next-release guide (PR #182, not yet merged) lists this redesign as **Step 5**, and
the features that wait for a workspace as **Step 5b**. Issue #252 stays open until both sign-off lines above
are filled by the co-owners.
