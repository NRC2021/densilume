---
name: Feature
about: "A new or changed capability for the photographer."
title: "#<issue> <short title>"
labels: ["type: feature"]
---

<!--
Title: GitHub assigns the number when the issue is created; then rename it to "#<number> <short title>". No other ID in the title (no PAR-xx, no milestone code).
Fill in every section and delete these comments. The PR that closes this issue uses the same sections (.github/pull_request_template.md).
-->

# Type: feature

<!-- Keep the parts of this line that apply. "Blocked by" lists the issues that must be closed before work starts ("Blocked by: none" when it can start now); add the same links on GitHub. -->
Part of #<tracking issue> · Blocked by #<issue>, #<issue>

## What this does for the user

<!-- What the photographer wants to do that they can't today, and what they can do once this lands. Plain language, for someone who never reads the code: no file names, no op ids. -->

## Changes

<!-- One line per change the PR should make, starting with its kind (Add, Fix, Change, Remove, Docs), then where it lives and what it does. -->
- **Add:** 
- **Change:** 

Done when the PR's code has been reviewed and is as airtight as we can get it within this scope.

### Assumptions Made

<!-- Decisions already taken while scoping: what is in and out of scope, defaults to keep, and the plan section or ADR that settles it. Write "None." if there are none. -->
1. 

## Tests

<!-- The acceptance criteria, one checkbox each. Each becomes a test in the PR, unless it can only be checked by hand on the real scanner: say so, and add the needs-scanner label. Add one "(by hand)" box for what a person must see in the running app: the PR turns it into its manual test, docs/manual-tests/<issue>.md, written with /idiot-test (docs/manual-tests/README.md). -->
- [ ] 

Done when all unit tests (`xvfb-run -a python3 -m unittest discover -s tests`, or `GTK_A11Y=none python3 -m unittest discover -s tests` without `xvfb-run`), `scripts/lint.sh` and the required CI checks pass as expected.
