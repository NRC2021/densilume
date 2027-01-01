# ADR-0012: GUI redesign: four workspaces, a Jobs drawer and shareable themes

- Status: **ACCEPTED**. Approved by River (product and look) on 2026-12-21 —
  the four workspaces, the boot rule, the theme names and the Film Gate look,
  recorded on #253
  (https://github.com/NRC2021/densilume/issues/253#issuecomment-7935386398) —
  and by Luz (architecture) on 2026-12-22, in the review of PR #278.
  **Amended on 2026-12-27 (#405)** with River's layout decisions of 2026-12-21
  (decisions 16–21 and the section after them). The amended record needs both
  signatures again (see Approvals). Building the redesign, the theme engine and the
  new main window (#256–#260) included, waits until River and then Luz have signed it
  and River releases the work.
  **Amended on 2027-01-01 (#441)** with Luz's answers on #256 and #258: how theme CSS
  names a colour (import safety rule 5), what `--safe-mode` starts with (D5), and where
  the window switches to its narrow form (the layout options and D-scale). This amendment
  has its own two signature lines (see Approvals).
- Date: 2026-12-16; revised 2026-12-18 after review (theme name, shortcuts, safety rules);
  revised 2026-12-19 (theme names chosen after a recorded name search, label map completed);
  revised 2026-12-21 (Preferences inside the main window; D11 rules); accepted 2026-12-22;
  amended 2026-12-27 (#405: D-scale, D-control, D-later, D-flow, D-roll and D-order, River's
  four decisions of 2026-12-21, and changes to D7 and D10); revised 2026-12-27 after Luz's
  review of #413 (which finished file a save may replace, scans rendering like Develop,
  where the settings history is kept, one undo history in Capture, and #256–#260 waiting
  for the signatures); amended 2027-01-01 (#441: import safety rule 5, D5, the layout
  options and D-scale)
- Deciders: River (CEO, QA), Luz (CSE)
- Supersedes: ADR-0009 decision 1 (the separate Preview window) and the single stylesheet
  from #56. It keeps ADR-0009's honesty rules.
- Related: tracker #251; the redesign plan
  [`docs/plans/gui-redesign.md`](../plans/gui-redesign.md); the wireframes
  [`docs/wireframes/`](../wireframes/README.md); issues #252–#277 and #405–#412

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
   - `--safe-mode` starts in Native with the default layout. The saved layout is kept,
     and the next normal start uses it again (#258, L5; amended 2027-01-01, #441).
   - High contrast means Native unless the theme declares support.
   - With animations turned off, every motion duration is zero.
6. **D6 — User theme storage.** User themes live in
   `~/.config/densilume/themes/<id>/`.
7. **D7 — Settings defaults.** New defaults: `theme_id`, `layout_follow_theme`,
   `layout_overrides`, `capture_output_dir`, and `engines`, which replaces `adapters`
   and `queue_adapters` with a migration.
   - **Amended 2026-12-27 (#405):** D-scale (decision 16) adds one more saved setting:
     the position of each workspace's divider between the picture and the tools, so the
     app remembers where you left it. #258 names the key and adds it to
     `settings.DEFAULTS`.
   - Any other setting that decisions 16–21 turn out to need is added to
     `settings.DEFAULTS` by the issue that builds it, and listed here in that issue's
     pull request. A frame's own settings are not app settings: they live in the frame's
     settings file beside its capture (D-later).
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
      window instead of quitting; Ctrl+Z and Ctrl+Shift+Z say "in Capture and Develop"
      (was "in the Edit pane").
    - Kept: Ctrl+Q, Ctrl+S, Ctrl+P, Ctrl+E, Esc, F1 (it already opened the shortcuts
      dialog; it stays), Ctrl+click (clone source) and the `\` key (flips Before/After;
      from Split it goes to Before).
    - **Amended 2026-12-27 (#405), from D-control (decision 17):**
      - Ctrl+Z and Ctrl+Shift+Z work in Capture too, not only in Develop. Capture keeps
        one history for the whole preview, in the order the changes were made, covering
        every exposure's settings and boxes. Undo also selects the exposure it changed,
        so deleting a box can be undone (#409; Luz's review of #413, River, 2026-12-27).
      - The `\` key works in Develop too, not only in Capture's canvas.
      - Shift with the arrow keys moves a focused slider in fine steps.
      - When the `Film base` box has focus, the arrow keys keep their own meaning: they
        move the box, and Shift with them resizes it, as the workspace map says. The two
        uses never clash, because each needs its own control to have focus.
      - No key is bound twice; the shortcuts dialog lists every key once.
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

Decisions 16–21 are River's layout decisions of 2026-12-21, which she released for the
record on 2026-12-26 and #405 wrote in on 2026-12-27. They add to the structure decisions
above and change none of the theme rules below. They rest on River's four decisions of
2026-12-21, recorded in the next section.

16. **D-scale — One layout for a laptop and a large monitor** (River, 2026-12-21).
    - Every workspace has a draggable divider between the picture and the tools, and the
      app remembers where you left it (a new setting, see D7).
    - The tools panel scrolls on its own, and its sections fold away.
    - Toolbars wrap, or put their extra buttons in a menu, so no toolbar forces the window
      wider.
    - A hidden workspace never sets the window's minimum size.
    - The window never opens taller than the screen.
    - Below the switch point, the tools become a sheet. That point is 900 px wide, or
      more when the arrangement needs more room (see Layout options).
    - The layout is checked at 1366×768 (a laptop), 1920×1080 and 2560×1440 (a large
      monitor), where the picture grows to use the extra room (#258). The wireframes are
      drawn at 1366×768 and 2560×1440.
17. **D-control — You are in control of every adjustment** (River, 2026-12-21).
    - Every adjustment has a slider, a typed value and its own reset, and there is a
      `Reset all`.
    - Shift with the arrow keys gives fine steps (see D10).
    - Undo and redo work in Capture as well as Develop (#409). Capture keeps one history
      for the whole preview, in order, and Undo selects the exposure it changed (see D10;
      Luz's review of #413, River, 2026-12-27).
    - Before/After/Split and the `\` key work in both workspaces.
    - Both workspaces have a live colour readout under the pointer, and both have
      `Pick Color`.
    - The active tool is always highlighted.
    - Anything that won't reach the output says so on the tool itself, not in a toast.
18. **D-later — Changing a frame after the scan** (River, 2026-12-21).
    - A scanned frame is its capture plus its settings, kept on disk.
    - It opens in Develop with exactly the settings it was scanned with.
    - A tweak re-renders from the capture, never from a new scan.
    - Saving replaces the frame's one finished file (decision 1 below).
    - **Which finished file a save may replace** (Luz's review of #413; River,
      2026-12-27):
      - The app replaces a finished file only when the app wrote it and nothing has
        changed it since. A hash of the file, kept with the frame's settings, tells.
      - A finished file changed anywhere else, retouched in another program for example,
        is never replaced. The save uses a new name and says so.
      - The new file is written in full before the old one goes, so a failed save never
        costs a picture.
    - **Scans render the way Develop does** (Luz's review of #413; River, 2026-12-27):
      - Today a scan that uses only its original settings rounds after each tool, while
        Develop rounds once at the end. With white balance and levels, about half the
        pixels then differ by one level.
      - #408 moves scans to Develop's way of rendering, as a deliberate change with its
        own test. A frame opened and saved unchanged then gives the picture the scan
        wrote.
    - Settings survive a restart, and Capture can reopen a scanned frame.
    - Undo and the settings history let you go back.
    - **Where the settings history is kept** (Luz's review of #413; River, 2026-12-27):
      - Each save keeps the settings it replaced, so they can be restored after a
        restart, not only with Undo during a session. River's acceptance of this
        proposal settles that reading of "the settings history".
      - The history is kept in its own file beside the frame's settings file, not inside
        it, so an older version of the app still reads the settings file.
      - Only a limited number of saves is kept. #408 sets the number.
    - Built in #408.
19. **D-flow — Frames move from scanning to export** (River, 2026-12-21).
    - A `Develop these frames` button in Capture (decision 4 below).
    - The selection follows you from Capture to Develop to Export.
    - Export takes Develop's results, with the capture as the archive's original (#410).
      Results from the outside converters still reach Export through Library › Compare
      (D9).
20. **D-roll — A whole roll in one run** (River, 2026-12-21). One whole-roll run in Jobs,
    with progress, and a Stop that takes effect between frames. It does five things in
    order:
    1. detects or lays out every frame;
    2. scans them all;
    3. converts them in-house with the roll's film-base lock (#89);
    4. optionally runs Auto on each frame;
    5. exports every finished picture (roll export, #411).

    Built in #412, once Jobs (#267), roll export (#411) and the film-base lock (#89) are in.
21. **D-order — Looks come last** (River, 2026-12-21; decision 2 below). The workspaces are
    built with Native and Film Gate only. The other looks and theme sharing follow once
    Capture, Develop, Jobs and Export work.

### River's decisions of 2026-12-21

On 2026-12-21 River asked for the app to be easier to work in. Her reasons: she can't
always find the tools; the steps don't flow; the window doesn't suit both her laptop and her
large monitor; small changes after a scan are a pain; and she doesn't feel in control. She
decided four things, and decisions 16–21 come from them:

1. **Saving a tweak replaces the frame's one finished file** (River, 2026-12-21). The
   capture itself is never touched, and Undo plus the settings history let her go back.
   No more `_edited-2`, `-3` and so on.
2. **Layout first, looks later** (River, 2026-12-21). The workspaces are built with the
   plain look (Native) and the signature look (Film Gate) only. The other looks
   (#269–#272), the theme gallery (#259), and theme import and editing (#273, #274) come
   after Capture, Develop, Jobs and Export work.
3. **Only the real bugs in today's layout are fixed now** (River, 2026-12-21). Everything
   else waits for the redesign. The two such bugs are #406 (the window fits a laptop
   screen) and #407 (Scan, Convert, Export and Calibration scroll).
4. **After scanning a strip, she stays in Capture** (River, 2026-12-21), ready for the
   next strip. A `Develop these frames` button opens the new frames in Develop with their
   settings.

### The capture is the original

The capture, the file the scanner wrote, is the frame's original. Nothing in the redesign
ever writes to it, and Export archives it byte for byte as the original. The finished file is made from the capture and its settings. Replacing the
finished file when you save a tweak (decision 1) therefore keeps the rule that originals
are never modified: the original is the capture, and it is never touched. A file that
isn't a scanned frame (any TIFF opened in Develop) is its own original in the same way:
saving writes one finished file beside it and later saves replace that file, never the
TIFF you opened.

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
always present.

Below the switch point, the switcher moves to the bottom and the tools become a sheet.
Each arrangement has one switch point: 900 px wide, or the width its parts need side by
side if that is more. For example, a sidebar (200 px), a side filmstrip (about 180) and
the picture (360) need about 1,020 px even with the tools at only 280. The app works the
point out again when the layout, `Beginner`/`Expert` or the text size changes (#258;
amended 2027-01-01, #441).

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
   theme CSS may use token colours only (the `var(--lum-…)` custom properties, optionally
   inside `alpha()`; #256, amended 2027-01-01, #441), never literal hex, rgb/rgba,
   hsl/hsla or named colours, so theme CSS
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
- one layout that works on a 1366×768 laptop and on a 2560×1440 monitor (D-scale);
- one finished file per frame, re-rendered from its untouched capture whenever you change
  it (D-later), and a whole roll in one run (D-roll);
- self-contained panel slots leave the door open for multi-monitor panels later.

**Negative:**

- the separate Preview window and the eight-page sidebar are removed;
- the redesign is large (tracker #251 and its child issues: 26 at first, 32 since the
  2026-12-27 amendment added #405 and #408–#412) and blocks the next release;
- the theme system adds validation, fallback and contrast rules to maintain.

**Unchanged:**

- every hard constraint in `AGENTS.md`;
- originals are never modified (the capture is the original; see "The capture is the
  original"); labels stay honest; no trademarked names;
- the honesty rules of ADR-0006 and ADR-0009;
- the adapter manifest requirement of ADR-0005.

## Approvals

The first version of this record was accepted on 2026-12-22, as the Status line says,
and #252 closed when PR #278 merged. On 2026-12-27 #405 amended it with River's layout
decisions of 2026-12-21 (decisions 16–21, River's four decisions and the changes to D7 and
D10). Luz's review of #413 raised four points about saving and undo before signing.
River accepted Luz's proposals on 2026-12-27, and D10, D-control (decision 17) and
D-later (decision 18) now carry them. The amended record needs both signatures again.
River signs first, for product and look, and then Luz, for architecture, each with the
date:

- **River (product and look):** River (NRC2021)  Date: 2026-12-28
- **Luz (architecture):** Luz (LRobles917)  Date: 2026-12-30

Building the redesign waits until both lines are filled and River releases the work.
That includes the theme engine and the new main window (#256–#260), because the amended
decisions change them: D-scale shapes #257 and #258, and D-order moves #259's theme
gallery later (Luz's review of #413; River, 2026-12-27). Filling the lines is #405's
by-hand check. The next-release guide
([`docs/plans/next-release.md`](../plans/next-release.md)) lists this redesign as
**Step 5**, and the features that wait for a workspace as **Step 5b**.

On 2027-01-01 #441 amended three rules, from Luz's answers on #256 and #258: import
safety rule 5, D5, and the switch point in the layout options and D-scale. The signatures
above still hold for everything else, and so does River's release of the work on
2026-12-30. The amendment needs both signatures, each with the date:

- **River (product and look):** ____________________  Date: __________
- **Luz (architecture):** ____________________  Date: __________

Filling these two lines is #441's by-hand check.
