# Legal Compliance Analysis — Lumenosity

**Date:** 2026-11-29  
**Prepared by:** Bulk Loader  
**Reviewed by:** Luz (account owner)  
**Status:** Compliant — see analysis below

---

## Summary

Lumenosity is a **subprocess orchestrator**. It invokes
external converter tools via their command-line interfaces, captures
output, and manages files. It does not link against, embed, modify,
or redistribute any third-party tool's source code or binaries.

**Conclusion:** Our code is legally distinct from the tools it
invokes. However, as a conservative measure, we license our code
under GPL-3.0 to eliminate any ambiguity.

---

## Dependency licenses

| Tool | License | How we use it | Compliance |
|---|---|---|---|
| **NegPy** (0.71.1) | GPL-3.0 | Invoke AppImage via CLI (`--render`) | ✅ Subprocess invocation does not create a derivative work (GPL FAQ: "mere aggregation") |
| **darktable** (5.4.0) | GPL-3.0-or-later | Invoke snap binary via `snap run --shell` | ✅ Same as above |
| **Negative Vibes** (`nv-cli`) | GPL-3.0 | Invoke locally built binary via CLI (`render`) | ✅ We build from official source for personal use; we do not redistribute the binary |
| **minilab** (0.10.2) | MPL-2.0 | Invoke binary via CLI (`develop`) | ✅ MPL is file-level copyleft; we include no MPL code |
| **FilmScanKit** (local) | GPL-3.0 (own code); bundled LaMa ONNX model: Apache-2.0 | Invoke via venv Python | ✅ Own clean-room code, licensed by its copyright holders (Luz and River); the model keeps its upstream Apache-2.0 — see FilmScanKit `THIRD_PARTY.md` |
| GTK4 / libadwaita | LGPL-2.1+ | Via PyGObject (system-installed) | ✅ Dynamic linking; LGPL permits this |
| Python / PIL | PSF / MIT-CMU | System-installed interpreter and library | ✅ Permissive |
| Ruff (0.17.6, development only) | MIT | Linter run by developers and CI (`scripts/install_ruff.sh`, `scripts/lint.sh`); a standalone release binary installed user-locally under `~/.local` | ✅ Permissive; never shipped with, bundled into or invoked by the app (GitHub #146) |
| **ArgyllCMS** (3.5.0; `scanin`, `colprof`), *proposed, not adopted* | AGPL-3.0 (almost all of it); GPL-2.0+ (instrument drivers); MIT (`icc`, `cgats`) | Would be run as separate programs from a user-local upstream install (issue #110) | ⏳ Audit below; adoption needs a co-owner's sign-off. Not installed, not bundled |

---

## Legal basis

### Why subprocess invocation is not a derivative work

The GNU GPL FAQ (https://www.gnu.org/licenses/gpl-faq.html#MereAggregation)
states:

> "Where's the line between two separate programs, and one program with
> two parts? This is a legal question, which ultimately judges will
> decide. We believe that a proper criterion depends both on the
> mechanism of communication (exec, pipes, rpc, function calls within
> a shared address space) and the semantics of the communication (what
> kinds of information are interchanged)."

> "If the programs are **merely aggregated** — if the communication is
> at the level of shells, exec, or IPC — then they are separate
> programs."

Our adapters invoke tools via `subprocess.run()` (equivalent to
`exec`), pass file paths and CLI arguments, and read output files.
No shared libraries, no shared memory, no linked code. This is
clearly separate programs.

### What we do NOT do

- We do not redistribute any third-party binary in our repository.
- We do not embed or vendor any third-party source code.
- We do not modify any third-party binary.
- We do not reverse engineer any proprietary software.
- We do not use VueScan or any proprietary scanning software.

### Our license

We license Lumenosity under **GPL-3.0** as a
conservative choice. This is not legally required (subprocess
orchestration does not make us a derivative work), but it:
1. Eliminates any argument about "integration" with GPL tools.
2. Simplifies compliance if the project ever bundles tools.
3. Is consistent with the free-software ethos of the project.

---

## FilmScanKit note

FilmScanKit is a pre-existing local project at
`/home/river/Applications/FilmScanKit/`, written clean-room for the
account owner — no third-party source is embedded. It is used as a
local dependency only (not redistributed); the account owner (Luz,
with River) holds its copyright.

**Resolved 2026-11-29 (GitHub issue #7).** The copyright holders
licensed FilmScanKit's code under **GPL-3.0** (matching this
project) — a canonical `LICENSE` file now sits in the project root
(md5 `1ebbd3e34237af26da5dc08a4e440464`, byte-identical to this
repo's LICENSE). The one bundled third-party asset, the LaMa ONNX
model (`models/inpainting_lama.onnx`, from OpenCV Zoo's
`opencv/inpainting_lama`), stays under its upstream **Apache-2.0**
license, recorded in FilmScanKit's `THIRD_PARTY.md`. Apache-2.0 is
one-way compatible with GPL-3.0; attribution and license text are
preserved. No dependency of Lumenosity remains
unlicensed.

---

## VueScan

VueScan was never installed, used, downloaded, or analysed during
this project. No reverse engineering of any proprietary software
was performed. This is a hard constraint from ADR-0003 and is
maintained.

---

## Epson scanner software

The `epkowa`/`iscan` backend and the `iscan-plugin-perfection-v550`
package are distributed by Epson under their own non-free license
(`COPYING.EPSON`). We use them as installed system packages — we
do not redistribute, modify, or reverse engineer them. Our code
invokes `scanimage` (a free SANE utility) which in turn uses the
backend.

---

## ArgyllCMS audit for IT8 scanner profiling (issue #110, ADR-0011 decision D5)

**Date:** 2026-12-20
**Prepared by:** Claude, for River (NRC2021)
**Review:** audit text approved by Luz on 2026-12-21. The decision is still open, and either
co-owner may make it (see *Options for the co-owners*)
**Status:** audit written. ArgyllCMS is **not adopted** and nothing about it is installed.

This section is a reading of the upstream licence texts, not legal advice. It was written
without downloading, installing, building or running any ArgyllCMS software. Every fact
below comes from the upstream pages and licence texts listed under *Sources*, fetched on
2026-12-20; the conclusions are this audit's reading of them. The one secondary source,
Debian's copyright file, is marked as such.

**The question (ADR-0011 D5).** May Lumenosity (GPL-3.0) offer IT8 scanner
profiling by running ArgyllCMS's `scanin` and `colprof`? Issue #110 notes that ArgyllCMS
has AGPL and GPL components, and asks for a no-sudo, user-local install under
`~/.local/opt/densilume/`.

### Short answer

- **Yes, under conditions.** Running the tools as separate programs that the user installs
  from upstream, with nothing bundled, is allowed, and it needs **no change to
  Lumenosity's licence**.
- **Why no change is needed.** Upstream's own terms say a front end that uses ArgyllCMS
  must be "available under a GPL compatible license". Lumenosity is GPL-3.0, which is one.
  GPL-3.0 §13 and AGPL-3.0 §13 both allow the two to be combined.
- **What the answer depends on.** It holds while Lumenosity stays GPL-3.0 (or another
  GPL-compatible licence), and while ArgyllCMS is neither bundled nor modified. Either of
  those changing needs a new audit, or a commercial licence from the author.

### What the project would use

ArgyllCMS (Graeme W. Gill; current release 3.5.0, 2026-02-04) is source code that
compiles into command-line tools. The #110 plan uses two:

- `scanin` reads a scan of an IT8 target, a chart-recognition file (`.cht`) and the
  target's reference values (`.cie`), and writes a `.ti3` data file.
- `colprof` turns the `.ti3` into an input ICC profile.

Both read and write files. Neither takes readings from a colour-measurement instrument.
The target's reference file is supplied by the user.

### Components and licences

| Component | Licence | Where upstream says so |
|---|---|---|
| "Almost all of the source code and provided executable files", including `scanin` and `colprof` | **AGPL-3.0** (version 3; upstream does not write "or later") | ArgyllDoc "Copyright, Licensing & Trade Mark"; `commercialuse.html`; `License.txt` |
| Instrument-driver files (those collected into `instlib.zip` by `spectro/instlib.ksh`) and `xicc/ccmx.h`, `xicc/ccmx.c` | GPL-2.0-or-later (`License2.txt`) | ArgyllDoc |
| `spectro/colorhug.[ch]` (R. Hughes, 2011) | GPL-2.0-or-later | ArgyllDoc |
| `spectro/spec2cie.c` (G. Fuernkranz, 2005) | GPL-2.0-or-later, offered under v3 in `License3.txt` | ArgyllDoc |
| `icc/`, `cgats/`, `jcnf/`, `ucmm/`, `spectro/xdg_bds.*`, `spectro/aglob.*` | MIT (`License4.txt`) | ArgyllDoc |
| `yajl/` (L. Hilaiel) | ISC | ArgyllDoc |
| Bundled TIFF library | MIT/BSD-like (`tiff/COPYRIGHT`) | ArgyllDoc |
| Bundled IJG JPEG library (`jpg/`) | An "MIT"/"BSD"-like permissive licence (`jpg/README`) | ArgyllDoc |
| `xicc/iccjpeg.[ch]` (from lcms, M. Maria Saguer) | An "MIT"/"BSD"-like permissive licence (Debian: Expat) | ArgyllDoc; Debian |
| mongoose web server (S. Lyubka; Debian: `spectro/mongoose.*`) | MIT (Debian: Expat) | ArgyllDoc; Debian |
| axTLS (C. Rich; `ccast/axTLS/`) | An "MIT"/"BSD"-like permissive licence (`ccast/axTLS/LICENSE`; Debian: BSD-3) | ArgyllDoc; Debian |
| x3dom (`plot/x3dom.*`) | Dual MIT and GPL (`plot/X3DOM_LICENSE.txt`; Debian: MIT and GPL-3+) | ArgyllDoc; Debian |
| libusb-win32 and the Windows USB installer (libwdi) | GPL-2.0+ and LGPL-3.0+ | ArgyllDoc. Windows distribution only; irrelevant on Ubuntu |
| Documentation | GFDL-1.3 | ArgyllDoc |
| Standalone `icclib` / `cgatslib` releases | A free-use, BSD-like licence (upstream's words) | `icclibsrc.html`. We would not use them |
| Profiles that ArgyllCMS creates | **Not subject to any claim by the author.** Assumed to belong to the person who gathers the data and has the profile made | ArgyllDoc |
| Commercial / non-GPL licence | Offered by the author for the code he owns, through Computer Graphics Technology P.L. | `commercialuse.html` |

Cross-check (secondary): Debian's `argyll` copyright file says AGPL-3 for `Files: *`, and
lists Expat, BSD-2/3, MIT, GPL-2+, GPL-3+, LGPL-2+, Apache-2.0 and public-domain files for
the rest. All of those can sit inside an AGPL-3.0 whole, so nothing in either list
is incompatible with GPL-3.0 or AGPL-3.0. Debian's list names a few more GPL-2+ files
(`numlib/numsup.*`, `rspl/rspl1.*`, `h/sort.h`, `xicc/xspect.c`) than upstream does. That
makes no difference to the conclusion.

**What this audit did not check.** It did not read the source tree or the Linux binary
archive, because nothing was downloaded. Which libraries `scanin` and `colprof` are built
from, and the per-file licences inside `ref/` (chart templates and sample files), are
unverified. Step 2 must compare the installed copy's licence files with this table.

### Is a user-local install without sudo allowed?

**Technically, yes.** Upstream's install notes say ArgyllCMS "doesn't come with any
installation programs or scripts, so installation is a manual process". For Linux, the
user unpacks the `.tgz` in a location of their choosing (the notes suggest `/usr/local/`
or `$HOME/bin/`) and puts `Argyll_V3.5.0/bin` on `PATH`. The `udev` and group changes in
the notes (which normally need root) are for colour-measurement instruments only. We have none,
and `scanin` and `colprof` do not use one. A copy under
`~/.local/opt/lumenosity/argyll/` (the converter-tools folder, `~/.local/opt/densilume/`
before #420) therefore fits the "no sudo, no pip" rule. The
distribution package (`apt install argyll`) needs sudo, so it is out of bounds, and
upstream warns that distribution builds can differ from its own.

**Legally, yes.** AGPL-3.0 §2 "explicitly affirms your unlimited permission to run the
unmodified Program", and lets you "make, run and propagate covered works that you do not
convey, without conditions". A user who downloads upstream's own archive and runs it
unmodified on their own machine is covered. Lumenosity would not be conveying a copy.
The obligation to offer source (AGPL §6) falls on whoever conveys the binary, which is
upstream, who publishes the source archive beside the binaries.

### What the project must do if it runs the tools as separate processes

1. **Separate processes only.** Call `scanin` and `colprof` with `subprocess`, passing
   argv and files, as the five converter adapters already do. No linking, no import, no
   copied ArgyllCMS source, headers, chart or reference files. `scanin` needs the
   chart-recognition file `it8.cht` from ArgyllCMS's `ref/` folder: the wrapper reads it from
   the user's install, and never copies or ships it.
2. **No bundling or redistribution.** Never commit, package or attach the ArgyllCMS
   archive or binaries (repository, release, AppImage, installer). The user installs it
   from upstream. If a later packaging step (PAR-06) wants to bundle it, that needs a new
   audit: AGPL §6 would then require the matching source and licence texts to ship or be
   offered with it.
3. **No modification.** Run upstream's unmodified build. A patched copy that is passed on
   to anyone must be published under AGPL-3.0, and §13 applies if its users reach it over
   a network.
4. **Record the tool.** Add ArgyllCMS to `tools_manifest.json` (name, version, upstream
   URL, SHA-256, licence AGPL-3.0), as for the other tools. A hand install has no installer
   to write that entry, so Lumenosity writes it itself the first time it finds the tools:
   the version they report, their install path, and the SHA-256 of the `scanin` and
   `colprof` it found. Step 2 confirms this.
5. **Write a manifest for every run.** The wrapper follows the adapter pattern
   (ADR-0005): `<tool>_manifest.json` with tool version, command, exit code and output
   hashes, plus the licence and a link to the upstream source page.
6. **Source link and notice.** Credit "ArgyllCMS, © Graeme W. Gill, AGPL-3.0, run as a
   separate program", with a link to `https://www.argyllcms.com/downloadsrc.html`, in the
   IT8 profiling UI's text and `docs/USER_MANUAL.md`. AGPL does not require this for
   separate use. It is the courtesy upstream asks for, and it makes the dependency visible.
7. **Honest, plain labelling.** Say "profile built with ArgyllCMS". Use the name only as
   fact, and do not imply endorsement. Upstream treats "ArgyllCMS" as a trade mark
   (its section is headed "Copyright, Licensing & Trade Mark"). Copies that are materially
   unchanged may be referred to as ArgyllCMS. Versions that are "materially changed or have
   missing functionality must be clearly marked as such", and separately, in its
   moral-rights paragraph, "should be renamed". Lumenosity runs the unchanged upstream
   build, so it may use the name.
8. **Optional by design.** Detect the tools at runtime and hide the feature when they are
   missing, as unavailable converter adapters are hidden. Lumenosity must keep working
   with no ArgyllCMS present.
9. **User-supplied reference data.** IT8 target reference files belong to their
   publishers. Do not ship them. The user points the app at theirs.
10. **Keep Lumenosity GPL-compatible.** See the next section.

The profiles produced may be stored, embedded in exports and archived without restriction
(upstream's statement above).

### Would any part force a licence change?

**No.**

- Lumenosity is already GPL-3.0. GPL-3.0 §13 gives "permission to link or combine any
  covered work with a work licensed under version 3 of the GNU Affero General Public
  License into a single combined work, and to convey the resulting work", and AGPL-3.0
  §13 says the same in the other direction. Each part keeps its own terms.
- Upstream takes a stricter view than the GPL FAQ reasoning used for the five converters
  above. It says front ends and GUIs "are derived works … irrespective of whether
  ArgyllCMS code is packaged with them or not", and that distributing them needs "all the
  elements … also made available under a GPL compatible license". Lumenosity's source is
  public under GPL-3.0, so that condition is met. This audit does not need to settle which
  view is right, because the project satisfies both.
- AGPL §13 (source for network users) applies only to a **modified** version that users
  reach **remotely**. Lumenosity is a local desktop app that runs an unmodified tool.
- The GPL-2.0-or-later, MIT, ISC and BSD parts raise no compatibility question.

**What would change the answer:** relicensing Lumenosity to a licence that is not
GPL-compatible; bundling ArgyllCMS in a closed or non-GPL distribution; linking its
libraries; modifying it and offering it to remote users. Each would need a commercial
licence from the author (`commercialuse.html`), or the feature would have to go.

### Options for the co-owners

This needs a decision from River and Luz. Either may decide, and the issue keeps its
`needs-decision` label until then.

**Option A: adopt ArgyllCMS under the conditions above.**

- #110's code step can start once its blocker, #108, is closed: the wrapper in
  `studio/it8.py`, the target-scan UI, and storing and applying the profile through #108's
  input-profile slot.
- Lumenosity's licence stays GPL-3.0. ArgyllCMS stays a separate, optional, user-installed
  AGPL-3.0 tool.
- The user installs ArgyllCMS themselves, from upstream, once. The feature stays hidden
  until they do. Whether `install.sh` should help with that is a smaller choice for step 2:
  recommended is a documented manual install with the SHA-256 in `tools_manifest.json`,
  and no download in `install.sh`.
- Obligations from now on: the ten conditions above, and a fresh audit before any packaging
  that bundles it, any relicensing, any patch to ArgyllCMS, or any network-service use.
- Upstream's licence terms or the release could change, so the pinned version and its
  licence files are re-checked when the tool is upgraded.

**Option B: close #110 as not planned.**

- Nothing in the app or its licence changes. The IT8 row of the parity plan (PAR-62)
  stays MISSING, and the input-profile slot that #108 adds for #110 stays unused.
- Scanner-specific input profiles remain impossible in Lumenosity. Output profiles on
  export (#4, and #108 when it lands) are not affected.
- The only alternative route is Lumenosity building its own IT8 profile maker. ADR-0011
  allows in-house colour code, but this is much bigger than a wrapper and would be a new
  issue.
- D5 would be recorded as "not adopted".

**Either way, a co-owner's sign-off should be written on #110** and recorded against D5
in `docs/plans/silverfast-parity.md` (§6) and ADR-0011. The first box under #110's
"## Tests" ("The audit is merged and approved before any code") is met only when this
section is merged and a co-owner approves it.

### Sources

All read on 2026-12-20 from `https://www.argyllcms.com/`: `doc/License.txt` (GNU AGPL
version 3), `doc/ArgyllDoc.html` ("Copyright, Licensing & Trade Mark"),
`commercialuse.html`, `icclibsrc.html`, `downloadsrc.html`, `downloadlinux.html`,
`doc/Installing.html`, `doc/Installing_Linux.html`, `doc/scanin.html`, `doc/colprof.html`.
Also this repository's `LICENSE` (GPL-3.0 §13) and Debian's `argyll` copyright file
(`metadata.ftp-master.debian.org/changelogs/main/a/argyll/unstable_copyright`), the secondary
source.

Re-read on 2026-12-21, after Luz's review: `doc/ArgyllDoc.html` (V3.5.0, for the trade-mark
wording and the IJG JPEG, iccjpeg, mongoose, axTLS and x3dom rows) and Debian's copyright
file for `argyll` 3.3.0+repack-1 (`sources.debian.org`), which gives `h/sort.h` and
`xicc/xspect.c` as GPL-2+. Debian strips the bundled `jpeg/`, `tiff/`, `zlib/` and `png/`
folders, so its file gives no licence for them.

---

## Conclusion

Lumenosity is **legally compliant**. It is a thin
orchestration layer over freely-available open-source tools,
invoked via standard CLI subprocess calls. Our GPL-3.0 license is
a conservative choice that simplifies compliance.
