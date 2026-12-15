---
name: Chore
about: "Tests, tooling, CI, repo process or refactoring; nothing changes in the app."
title: "#<issue> <short title>"
labels: ["type: chore"]
---

<!--
Title: GitHub assigns the number when the issue is created; then rename it to "#<number> <short title>". No other ID in the title (no PAR-xx, no milestone code).
Fill in every section and delete these comments. The PR that closes this issue uses the same sections (.github/pull_request_template.md).
-->

# Type: chore

<!-- Keep the parts of this line that apply, or delete it. "Blocked by" lists the issues that must be closed before work starts; add the same links on GitHub. -->
Part of #<tracking issue> · Blocked by #<issue>

## What this does for the user

<!-- Why this is worth doing now and what gets easier or safer. Confirm nothing changes for the photographer using the app. Plain language, for someone who never reads the code. -->

## Changes

<!-- One line per change the PR should make, starting with its kind (Add, Fix, Change, Remove, Docs). -->
- **Change:** 
- **Add:** 

Done when the PR's code has been reviewed and is as airtight as we can get it within this scope.

### Assumptions Made

<!-- Decisions already taken while scoping: what is in and out of scope, behaviour that must stay byte-identical. Write "None." if there are none. -->
1. 

## Tests

<!-- The tests the PR should add or change. For pure process work, "None:" and why. -->
- 

Done when all unit tests (`xvfb-run -a python3 -m unittest discover -s tests`, or `GTK_A11Y=none python3 -m unittest discover -s tests` without `xvfb-run`), `scripts/lint.sh` and the required CI checks pass as expected.
