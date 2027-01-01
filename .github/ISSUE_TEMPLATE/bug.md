---
name: Bug
about: "Something that should work doesn't."
title: "#<issue> <short title>"
labels: ["type: bug"]
---

<!--
Title: GitHub assigns the number when the issue is created; then rename it to "#<number> <short title>". No other ID in the title (no PAR-xx, no milestone code).
Fill in every section and delete these comments. The PR that closes this issue uses the same sections (.github/pull_request_template.md).
-->

# Type: bug

<!-- Keep the parts of this line that apply, or delete it. "Blocked by" lists the issues that must be closed before work starts; add the same links on GitHub. -->
Part of #<tracking issue> · Blocked by #<issue>

## What this does for the user

<!-- What goes wrong, for whom, and what should happen instead. Steps to see it, and where: which pane, which kind of file, scanner connected or not, installed app or `python3 -m studio`. Plain language, for someone who never reads the code. -->

## Changes

<!-- One line per change the PR should make, starting with its kind (Add, Fix, Change, Remove, Docs). -->
- **Fix:** 
- **Add:** 

Done when the PR's code has been reviewed and is as airtight as we can get it within this scope.

### Assumptions Made

<!-- Decisions already taken while scoping: what is in and out of scope, defaults to keep, behaviour to leave alone. Write "None." if there are none. -->
1. 

## Tests

<!-- The regression test the PR should add: it fails today and passes after the fix. If it can only be seen on the real scanner, say so and add the needs-scanner label. Add one "(by hand)" box for what a person must see in the running app: the PR turns it into its manual test, docs/manual-tests/<issue>.md, written with /idiot-test (docs/manual-tests/README.md). -->
- [ ] 

Done when all unit tests (`xvfb-run -a python3 -m unittest discover -s tests`, or `GTK_A11Y=none python3 -m unittest discover -s tests` without `xvfb-run`), `scripts/lint.sh` and the required CI checks pass as expected.
