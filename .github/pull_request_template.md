<!--
Title: #<issue> <what it does for the user> (<branch>). The branch is <initials><issue>-dsl: lr for Luz, rc for River.
Example: "#82 Global colour balance, saturation and vibrance (rc82-dsl)". No other ID in the title (no PAR-xx, no milestone code).
Label: the "type:" label that matches the Type line below.
Fill in every section and delete these comments. AGENTS.md → Issues, branches and PRs has the full rules.
-->

# Type: <bug | feature | performance | docs | chore>

Closes #<issue>

## What this does for the user

<!-- Two or three sentences in plain language for someone who never reads the code: what the photographer can do now, or what no longer goes wrong, and when they would notice. No file names, no op ids. -->

## Changes

<!-- One line per change, starting with its kind (Added, Fixed, Changed, Removed, Docs), then where it lives and what it does. A changed UI string needs a Docs line for docs/USER_MANUAL.md. -->
- **Added:** 
- **Fixed:** 

- [ ] The code has been reviewed and is as airtight as we could get it within the scope of this issue. <!-- how: self-review, /code-review, a person -->

### Assumptions Made

<!-- Every decision someone could reasonably have made differently: defaults picked, edge cases handled one way, behaviour kept on purpose, and anything left out of scope (with the follow-up issue, if one was filed). Write "None." if there were none. -->
1. 

## Tests

<!-- One line per test added or changed: the test module and class, how many tests, what it proves, and whether it failed before this change (a regression test should). Tick off each acceptance criterion from the issue's Tests section and name the test that proves it. For docs or chore with no new tests, write "None:" and why. -->
- `tests/test_<module>.py` `<TestClass>` (<n> tests): <what it proves>. Regression: fails without this change.

- [ ] All unit tests and required CI checks passed as expected. `xvfb-run -a python3 -m unittest discover -s tests` (or, on a desktop session without `xvfb-run`, `GTK_A11Y=none python3 -m unittest discover -s tests`): <n> tests OK; `scripts/lint.sh` clean; `timeout 5 python3 -m studio` exited 124 with no `GLib-GIO-CRITICAL`.

<!-- Not verified: anything only a hands-on check can confirm that wasn't checked (the real V550, a real roll of film, the installed app). River's QA pass picks these up. Delete if none. -->

## Manual test

<!-- Feature and bug PRs only; delete this section for docs, chore and performance PRs. Two checks read it (docs/manual-tests/README.md, issue #447).
Write the test with /idiot-test: docs/manual-tests/<issue>.md, committed on this branch. The box stays empty until the person who ran the test ticks it and fills in their name and the date (YYYY-MM-DD). An agent ticks it only from that person's written reply with every step PASS, never on its own run.
When nothing in the app can show this change, replace the Steps line with "Not applicable: <one sentence on why>" and the box with:
- [ ] No manual test needed — agreed by <name> on <YYYY-MM-DD>.
-->
Steps: `docs/manual-tests/<issue>.md`

- [ ] Manual test passed — run by <name> on <YYYY-MM-DD>. Every step matched.

<!-- Which model wrote the change. Keep this as the very last line, after any "Generated with" line: a squash merge turns this text into the commit message on main, and git only reads the last paragraph as trailers. One "Model:" line per model that wrote part of it. Delete the line if no model did. -->
Model: <provider>/<model>
