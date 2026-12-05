# Legal Compliance Analysis — Densilume Studio

**Date:** 2026-11-29  
**Prepared by:** Bulk Loader  
**Reviewed by:** Luz (account owner)  
**Status:** Compliant — see analysis below

---

## Summary

Densilume Studio is a **subprocess orchestrator**. It invokes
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

We license Densilume Studio under **GPL-3.0** as a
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
preserved. No dependency of Densilume Studio remains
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

## Conclusion

Densilume Studio is **legally compliant**. It is a thin
orchestration layer over freely-available open-source tools,
invoked via standard CLI subprocess calls. Our GPL-3.0 license is
a conservative choice that simplifies compliance.
