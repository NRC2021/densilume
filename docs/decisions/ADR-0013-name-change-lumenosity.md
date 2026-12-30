# ADR-0013: Name change: Lumenosity

- Status: **PROPOSED**. River decided the name on 2026-12-24 and the full sweep on
  2026-12-27, on #172. The record takes effect when River and Luz have both signed it
  (see Approvals).
- Date: 2026-12-27; amended 2026-12-30 with Luz's answers on #420 and #421
- Deciders: River (CEO, QA), Luz (CSE)
- Supersedes: ADR-0010 (the name Densilume Studio), including its rule that the old name
  must appear nowhere
- Related: #172 (the decision); #418 (this record); #419 (the names people see and type);
  #420 (the internal names and the migration); #116 and PR #293 (metadata in exported files);
  #256 and #273 (the theme files ADR-0012 plans)

## Context

The name is spelled Densilume, which reads "Den-sil-OO-may", but River says it
"Den-SEAL-ee-um". When the owners say the name differently from how it is spelled,
everyone else will too, and it gets harder to say, search for and recommend (#172). #172
offered three options:
1. keep Densilume;
2. Densilium;
3. Lumenosity, Luz's proposal: like Densilume, a blend of *density* and *illumination*,
   and easy to read, say and spell.

River chose **Lumenosity** on 2026-12-24
(https://github.com/NRC2021/densilume/issues/172#issuecomment-8020549251).

On 2026-12-27 Luz proposed keeping the internal names (the app id, the folders, the
settings files and the format ids), because nobody sees them and keeping them needs no
migration (https://github.com/NRC2021/densilume/issues/172#issuecomment-8113715386).
River heard that and chose a **full sweep** the same day. Her reasons:
- no permanent state with two names, and no problems later;
- now is the cheapest moment, because no exported file carries the metadata namespace
  yet and there are few users and files.

Some files already carry the old name as plain text. Merged multi-pass scans have said
"(Densilume Studio)" in their TIFF description since 1.1.2, and edited copies say
"Densilume Studio adjusted output". Nothing reads that text back, so those files need
nothing: they keep it, and new files say Lumenosity.

**Name check (#172, Assumption 3), 2026-12-27.** The checks ADR-0010 ran for Densilume
were run again:
- **GitHub:** no imaging project uses the name. The only match is an unrelated student
  repository under an account called Lumenosity.
- **PyPI:** `lumenosity` is free.
- **Flathub:** no app has the name.
- **The web:** no product of that name was found. Search engines offer "Lumosity" (a
  brain-training app) and "luminosity" instead.

That last point is the risk #172 named: Lumenosity sits next to the everyday word
*luminosity*, so a search for it may be "corrected". River chose the name with that risk
named. The docs therefore always spell the name in full.

## Decision

1. **The name is Lumenosity.** The app shows it as `Lumenosity`.
2. **The rename is a full sweep** (River, 2026-12-27). It covers everything people see or
   type (#419) and the internal names (#420):

   | | Before | After |
   |---|---|---|
   | Name shown | Densilume Studio | Lumenosity |
   | Command | `densilume` | `lumenosity` only, with no alias (#419) |
   | Menu entry and icon | `densilume.desktop`, `densilume.png` | `io.github.nrc2021.Lumenosity.desktop`, named after the app id because Flatpak requires it, and `lumenosity.png` (#419). Its `StartupWMClass` is the app's current id: `org.densilume.Studio` in #419, the new one in #420 (Luz, 2026-12-30) |
   | App id | `org.densilume.Studio` | `io.github.nrc2021.Lumenosity` (Luz, 2026-12-30; see below) |
   | Settings, cache and data folders | `~/.config/densilume/`, `~/.cache/densilume/`, `~/.local/share/densilume/` | `~/.config/lumenosity/`, `~/.cache/lumenosity/`, `~/.local/share/lumenosity/` (#420) |
   | Settings file beside a picture | `<file>.densilume.json`, and `<file>.densilume.unreadable-<n>.json` for one this build can't read | `<file>.lumenosity.json` and `<file>.lumenosity.unreadable-<n>.json` (#420) |
   | Format ids | `densilume.recipe/1`, `densilume.preset/1`, … | `lumenosity.recipe/1`, `lumenosity.preset/1`, … (#420) |
   | Settings hash that finished pictures and manifests record | worked out with `densilume.recipe/1` | unchanged: still worked out with `densilume.recipe/1`, which a test pins, so a recorded hash can always be checked against the settings that made the picture (Luz, 2026-12-30) |
   | Text the app writes into files it makes (the TIFF description) | `… Densilume Studio …` | `… Lumenosity …` (#419) |
   | Names the app suggests for new files | `densilume_scan.tiff`, `densilume_<date and time>/` | `lumenosity_scan.tiff`, `lumenosity_<date and time>/` (#419) |
   | Converter tools folder | `~/.local/opt/densilume/` | an existing folder stays where it is and is never copied or moved. Tools are read from `~/.local/opt/lumenosity/` first, then from the old folder, and new files go to the new one (River, 2026-12-27; Luz, 2026-12-30) |
   | Archive database marker | `DSLM` | `DSLM`, kept for new archives too (Luz, 2026-12-30) |
   | Metadata in exported files | none yet | prefix `lumenosity`, namespace `https://github.com/NRC2021/lumenosity/ns/1.0/` (#293) |
   | Metadata record beside a scan | none yet | `<scan>.lumenosity.meta.json`, schema `lumenosity.metadata/1`, from the start (#293; Luz, 2026-12-27) |
   | Theme files, planned in ADR-0012 and not built yet | `.densilume-theme`, format `densilume.theme/1`, user themes in `~/.config/densilume/themes/<id>/` | `.lumenosity-theme`, `lumenosity.theme/1`, `~/.config/lumenosity/themes/<id>/`, from the start (#256, #273) |
   | Colour tokens and style classes that theme CSS uses | `@ds_*` tokens (ADR-0012) and `ds-` classes (PR #280) | a prefix taken from the new name, which Luz picks in #256 before any theme file is shared: theme authors type these names, so changing them later would break their themes |
   | Python package | `studio` | `studio`, unchanged |
   | Repository | `NRC2021/densilume` | `NRC2021/lumenosity`, before the app goes to Flathub (see below). The rename itself doesn't wait for it |

   The app id follows [Flathub's rules](https://docs.flathub.org/docs/for-app-authors/requirements)
   for an app hosted on GitHub (Luz, 2026-12-30):
   - Everything before the last part is lowercase.
   - Flathub reads the last part as the repository's name: `io.github.nrc2021.Lumenosity`
     points to `github.com/NRC2021/Lumenosity`, and that address has to open when the app is
     submitted. Exceptions are possible, but only after a manual check. So the repository
     has to be called `lumenosity` before the app goes to Flathub. It doesn't have to happen
     now.

   ADR-0012 still gives the theme names above in their old form; open PR #413 (#405)
   edits it, so it is not changed here. The theme rows replace those names. PR #280
   (#256, on hold) writes the old ones today and takes the new ones before it lands.
   No theme file has been made yet, so nothing needs to carry over.
3. **Migration rules.**
   - Old files and folders are **copied**, never moved or deleted.
   - The app **reads the old names forever**. Raw archives are never rewritten, so their
     old names never go away.
   - The app **writes only the new names**. Where a file exists under both names, the new
     one is used.
   - The first start after the change copies the old folders once, and records that it
     has. It never copies again, and it leaves the old folders for the user to delete.
   - The copy step never writes to the old folders. If a copy fails, the app uses the old
     folder normally for that session, changes included, and the next start copies it with
     those changes. The settings and the archive are copied separately, so one can succeed
     while the other is tried again (River, 2026-12-27; Luz, 2026-12-30).

   #420 designs the details. Luz decides that design, because it reverses her proposal
   and is architecture. She settled it on 2026-12-30
   (https://github.com/NRC2021/densilume/issues/420#issuecomment-8228342779), and the
   table above carries her answers.
4. **The namespace address never changes.**
   `https://github.com/NRC2021/lumenosity/ns/1.0/` was proposed by Luz, and River said yes
   on 2026-12-27. It is only a fixed label: it never has to open as a web page. Once
   exported files carry it, it can't change, even if the repository is renamed.
5. **History keeps its names.** This replaces ADR-0010's rule that the old name must appear
   nowhere. Densilume stays:
   - in old `CHANGELOG.md` entries, older ADRs, the research files and the plans, which
     record their time;
   - in git history and in old issue and pull-request text;
   - in the code that reads old files and folders (rule 3).

   Everywhere else the name is Lumenosity.
6. **Order.**
   - This record comes first.
   - #419 follows it, once #415 (#388) and #417 (#390) have landed, because all three
     change the installer. #420 follows the design Luz settled on 2026-12-30.
   - Open pull requests that write today's names land first. Each rename then takes `main`
     in and renames whatever they added.
   - #172 closes when #418, #419 and #420 have merged.

## Consequences

**Positive:**

- one name, said the way it is spelled;
- new files carry only the new name, so the old name fades out as files are replaced;
- the app id, the namespace and the format ids are chosen once, before the app is
  published.

**Negative:**

- the app carries code that reads the old names forever;
- the sweep touches files that many open pull requests also touch, so the renames wait for
  them and then take `main` in;
- the first start after #420 copies the old folders once (#420 settles which), using some
  disk space until the user deletes the old ones;
- searches for the name may be "corrected" to Lumosity or luminosity;
- the repository has to be renamed `lumenosity` before the app goes to Flathub.

**Unchanged:**

- every hard constraint in `AGENTS.md`;
- originals are never modified: the migration copies, and raw archives are never
  rewritten;
- the honesty rules of ADR-0006 and ADR-0009.

## Approvals

River signs for product and Luz for architecture, each with the date:

- **River (product):** ____________________  Date: __________
- **Luz (architecture):** ____________________  Date: __________

Filling them is #418's by-hand check.
