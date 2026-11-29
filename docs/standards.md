# PickleScan Development Standards

**Status:** Draft, maintained by Big Pickle; approved by Boss Pickle at architecture gate.

## Language and tooling

- Rust core; formatting with `rustfmt`; linting with `clippy` (warnings denied in CI).
- GTK4 for the desktop shell; no image math in the UI layer.
- All shared types live in `pickle-types`; all cross-module contracts in `spec/`.
- No direct dependency between processing modules; dependencies flow through
  documented interfaces.

## Code standards

- Public API items documented with purpose, units, color space and error behavior.
- Pixel formats and bit depths explicit; no implicit 8-bit conversion.
- Processing operations deterministic given pinned inputs, profiles and model IDs.
- Errors typed; hardware, IO, color and processing errors distinguishable.
- Every module ships unit tests; integration tests live in `pickle-qa`.
- Untested code is not complete (governance rule 4).

## Git standards

- Branch naming: `agent/<agent-id>/<short-name>`.
- Integration branches: `integration/<milestone>`.
- Protected `main`; changes enter via reviewed integration.
- One agent per shared file at a time; coordination through Big Pickle.
- Commit messages: `<scope>: <imperative summary>` with issue/task ID where applicable.

## Research standards

- Follow `research/SOURCES.md`.
- Cite sources with URLs and access dates; label claims.
- Distinguish verified behavior, marketing claims and unverified reports.

## License standards

- Application GPL-3.0; professional functionality free and unrestricted.
- Audit every dependency, model and test dataset before distribution.
- Record in `docs/licenses/REGISTER.md`: name, version, license, URL,
  distribution implications, cross-platform impact, approver.
- Reject or isolate proprietary dependencies that block Windows/macOS ports.

## Quality standards

- Preserve original acquired bytes; checksums stored and verified.
- 16-bit/48-bit pipeline end to end where hardware supports it.
- Embedded ICC profiles on exported images.
- Restoration outputs expose masks/confidence and before/after comparison.
- QA benchmarks and reference materials documented before release.
