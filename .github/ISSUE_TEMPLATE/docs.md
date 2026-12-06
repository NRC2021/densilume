---
name: Docs
about: "Manual, guides, plans, ADRs, README, CLAUDE.md or AGENTS.md only; no behaviour change."
title: "#<issue> <short title>"
labels: ["type: docs"]
---

<!--
Title: GitHub assigns the number when the issue is created; then rename it to "#<number> <short title>". No other ID in the title (no PAR-xx, no milestone code).
Fill in every section and delete these comments. The PR that closes this issue uses the same sections (.github/pull_request_template.md).
-->

# Type: docs

## What this does for the user

<!-- Who reads this (the photographer, River, Luz, an AI agent), what is wrong or missing today, and what they should be able to do after reading. Plain language, for someone who never reads the code. -->

## Changes

<!-- One line per change the PR should make, starting with its kind (Add, Fix, Change, Remove, Docs). -->
- **Docs:** 
- **Docs:** 

Done when the PR's code has been reviewed and is as airtight as we can get it within this scope.

### Assumptions Made

<!-- Decisions already taken while scoping: which files are in and out of scope, what stays as it is. Write "None." if there are none. -->
1. 

## Tests

<!-- Usually "None:" and why. List any command in the docs that should be checked by running it, and any UI string that must match the app verbatim. -->
- 

Done when all unit tests (`xvfb-run -a python3 -m unittest discover -s tests`, or `GTK_A11Y=none python3 -m unittest discover -s tests` without `xvfb-run`), `scripts/lint.sh` and the required CI checks pass as expected.
