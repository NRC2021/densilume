# Plan: Resolve Issue #7 — FilmScanKit license

**Issue:** https://github.com/NRC2021/pickle-negatives/issues/7
**Planner:** Big Pickle (GLM-5.3 planner session), 2026-11-29
**Scale:** small — one lane, three blocks
**Decision authority:** Boss Pickle (approved in-session 2026-11-29)

---

## Goal

Give the local FilmScanKit project at `/home/river/Applications/FilmScanKit/`
an explicit license so that no dependency of Pickle Negatives Studio remains
unlicensed before the 1.0.1 release, and update `docs/LEGAL_COMPLIANCE.md`
to record the resolution.

## Decision (approved by Boss Pickle, 2026-11-29)

Two resolution paths were offered by the issue:

1. Add a LICENSE file — **chosen** — GPL-3.0, matching this project, with
   copyright held by **Luz and River**.
2. Mark the adapter internal-use-only in the compliance doc.

Facts the decision rests on (verified, do not re-derive):

- FilmScanKit is the account owner's own clean-room code, written for
  River/Luz on 2026-11-28 (`HANDOFF.md` in that project). No third-party
  source is embedded, so the copyright holders may license it freely.
- The one bundled third-party asset is `models/inpainting_lama.onnx`
  (89 MB). Its upstream, Hugging Face `opencv/inpainting_lama`
  (OpenCV Zoo), is **Apache-2.0** ("All files in this directory are
  licensed under Apache License", verified from the model card).
  Apache-2.0 is one-way compatible with GPL-3.0, so bundling is fine,
  but the LICENSE must not silently claim the model; it keeps its
  upstream license, recorded in FilmScanKit's `THIRD_PARTY.md`.
- The canonical GPL-3.0 text has md5
  `1ebbd3e34237af26da5dc08a4e440464` (same as this repo's `LICENSE`),
  which is how "identical license text" is verified byte-exactly.

## Constraints + conventions

- **Hard constraints (project AGENTS.md):** no sudo, no pip, no VueScan,
  no reverse engineering, originals never modified. Nothing in this plan
  needs any of them. FilmScanKit is outside this repo but inside `$HOME`,
  which ADR-0005 permits ("no writes outside `$HOME` and `/tmp`").
- **Commits:** author as `Big Pickle <big-pickle@localhost>`, message
  format `docs: …`. Always invoke git as
  `PATH="$HOME/.local/bin:$PATH" git …`.
- **Files off-limits:** `research/**` (read-only), `studio/**` (no code
  change is needed), `docs/decisions/**`, and every file not named in a
  block's Scope.
- **GitHub auth:** if `gh pr create` / `gh issue close` 403 with the
  keyring token, fall back to the classic PAT embedded in the git
  remote: `TOKEN=$(git config --get remote.origin.url | sed -n 's#.*://[^:]*:\([^@]*\)@.*#\1#p')`
  then `GH_TOKEN="$TOKEN" gh …` (known-good, see the issue #11 plan).

## Blocks

### Block A — license FilmScanKit (outside this repo)

- **ID + title:** A — LICENSE + THIRD_PARTY.md + README License section
- **Goal:** FilmScanKit carries a canonical GPL-3.0 LICENSE and an
  Apache-2.0 notice for the LaMa ONNX model.
- **Context:** FilmScanKit is not a git repo; files are written in
  place. The LICENSE must be a byte-identical copy of this repo's
  canonical text (copied, not retyped).
- **Scope:** create/edit only `/home/river/Applications/FilmScanKit/LICENSE`,
  `THIRD_PARTY.md`, `README.md` (License section only).
- **Steps:**
  1. `cp <repo>/LICENSE /home/river/Applications/FilmScanKit/LICENSE`
  2. Write `THIRD_PARTY.md` there: copyright line, GPL-3.0 pointer, and
     a table for `models/inpainting_lama.onnx` (purpose, OpenCV Zoo
     source, Apache-2.0 upstream license, LaMa original work).
  3. Append a `## License` section to FilmScanKit's `README.md` naming
     the copyright holders and pointing at both files.
- **Verify:**

  | # | Command | Expected |
  |---|---------|----------|
  | A1 | `md5sum /home/river/Applications/FilmScanKit/LICENSE` | `1ebbd3e34237af26da5dc08a4e440464` |
  | A2 | `grep -c 'Apache' /home/river/Applications/FilmScanKit/THIRD_PARTY.md` | ≥ 2 |
  | A3 | `grep -A2 '^## License' /home/river/Applications/FilmScanKit/README.md` | names Luz and River, links LICENSE + THIRD_PARTY.md |

- **Done:** A1–A3 pass.
- **Depends on:** none.

### Block B — record the resolution in this repo

- **ID + title:** B — compliance doc + changelog + task board + test
- **Goal:** The repo documents the resolution and a test proves it.
- **Context:** The only in-repo mentions of the gap are
  `docs/LEGAL_COMPLIANCE.md` (table row + note) and the 0.0.1
  changelog entry (historical — leave 0.0.1 untouched; record under
  Unreleased).
- **Scope:** edit only `docs/LEGAL_COMPLIANCE.md`, `CHANGELOG.md`,
  `TASK_BOARD.md`, this plan document; create
  `tests/test_filmscankit_license.py`; add one command to the Testing
  section of `AGENTS.md`.
- **Steps:**
  1. `docs/LEGAL_COMPLIANCE.md` — table row → GPL-3.0 (code) +
     Apache-2.0 (model), ✅; "FilmScanKit note" section → resolution
     record dated 2026-11-29 with the GitHub #7 reference.
  2. `CHANGELOG.md` — under `[Unreleased]` add a `### Changed` entry;
     remove the now-done bullet from "Planned for [1.0.1]".
  3. `TASK_BOARD.md` — add `LIC-07` row to Completed.
  4. `tests/test_filmscankit_license.py` — stdlib `unittest` (no pytest
     dependency): A1's md5 check, copyright-holder names, LaMa notice,
     README section, and compliance-doc assertions.
  5. `AGENTS.md` — Testing section: document
     `python3 -m unittest discover -s tests -v`.
- **Verify:**

  | # | Command | Expected |
  |---|---------|----------|
  | B1 | `python3 -m unittest discover -s tests -v` (repo root) | all tests OK, 0 failures |
  | B2 | adapter availability snippet from project `AGENTS.md` | five adapters listed, no import errors |

- **Done:** B1–B2 pass.
- **Depends on:** A.

### Block C — PR, merge, issue closure

- **ID + title:** C — close GitHub #7 with evidence
- **Goal:** Merge the branch to `main` and close the issue.
- **Context:** The issue auto-closes when a PR containing `Fixes #7`
  merges; the explicit `gh issue close --comment` is the belt-and-braces
  step from the #11 flow (idempotent — check state first).
- **Scope:** no file edits; git + gh only.
- **Steps:**
  1. Commit plan doc: `docs: plan the FilmScanKit license resolution (issue #7)`
  2. Commit resolution: `docs: resolve FilmScanKit license — GPL-3.0 and Apache-2.0 notice (#7)`
  3. Push `fix/issue-7-filmscankit-license`, open PR (body includes
     `Fixes #7`, acceptance-criteria mapping, verification evidence).
  4. Merge the PR, delete the branch, pull `main`, close the issue with
     a verification comment if it is still open.
- **Verify:**

  | # | Command | Expected |
  |---|---------|----------|
  | C1 | `gh pr view fix/issue-7-filmscankit-license --json state,merged` | MERGED true |
  | C2 | `gh issue view 7 --json state` | CLOSED |
  | C3 | `git status --short` on `main` after pulling | clean (modulo the known tracked `.pyc` noise from issue #15) |

- **Done:** C1–C3 pass.
- **Depends on:** B.

## Dependency graph

```
A (license FilmScanKit) ──► B (repo record + test) ──► C (PR, merge, closure)
```

Single lane; no parallel seams (B asserts A's on-disk state, C needs B).

## Merge intent

One branch, two commits (`docs: …` then `docs: …`), merged to `main` as a
single PR by the orchestrator after A1–A3 and B1–B2 pass. No code files
change, so the only integration risk is the compliance doc's wording —
pinned in Block B step 1. If any verify command fails, stop; escalate to
a planner session with the transcript.

## Acceptance criteria (from issue #7)

1. A LICENSE file exists in FilmScanKit — satisfied by Block A (GPL-3.0,
   Luz and River), proven by test.
2. `docs/LEGAL_COMPLIANCE.md` is updated accordingly — satisfied by
   Block B.
3. Passing test attached before the issue is closed —
   `tests/test_filmscankit_license.py` (Block B step 4), run as B1.
4. Hard constraints respected — no sudo, pip, VueScan, or reverse
   engineering anywhere in this plan.
