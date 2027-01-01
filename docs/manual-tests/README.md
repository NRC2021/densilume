# Manual tests (the "idiot test")

Unit tests check the code. A **manual test** checks the goal: a person opens the running app,
follows numbered steps, and sees with their own eyes that the fix or the new feature does what
its issue asked. River asked for it on 2027-01-01 and named it the "idiot test": the steps are
clear enough that nobody can get them wrong. Issue #447 set it up.

There is one file per issue, named after it: `docs/manual-tests/<issue>.md`. `TEMPLATE.md` is
the form every test follows. The `/idiot-test` skill (`.claude/skills/idiot-test/SKILL.md`)
writes one.

## When a manual test is needed

- **Every feature and every bug PR** needs one. Two GitHub checks enforce it:
  - **Manual test written** fails until the PR has a `## Manual test` section and its file
    `docs/manual-tests/<issue>.md` is complete.
  - **Manual test signed off** stays red until the person who ran the test ticks the
    "Manual test passed" box in that section with their name and the date. Ticking the box
    re-runs the check by itself.
- Docs, chore and performance PRs need none. A draft PR is checked when it leaves draft.
- **When nothing in the app can show the change** (a test-only fix, for example), the
  PR's section says `Not applicable:` and gives the reason in one sentence. A co-owner then
  ticks the "No manual test needed" box instead.

The unit-test check ("Lint, imports and unit tests") is separate. A PR that is waiting for its
manual test still shows green unit tests.

## Running a manual test

1. Open the test, either the file or the copy in the pull request.
2. Do **Before you start**. It says what to close, how to start the version being tested,
   and which files you need.
3. Do each step in order. Compare the screen with **You should see**.
4. If a step doesn't match, carry on with the rest if you can, and note what you saw.
5. Fill in the grey reply box at the end and send it back, in the chat or as a comment on the
   pull request.

You may also watch an agent do the steps, for example by sharing the screen or opening the
window in a browser. You still fill in the reply box from what you saw yourself.

## Replying

Each step gets one word:

- **PASS**: you saw what "You should see" describes.
- **FAIL**: you saw something else. Write what you saw instead.
- **SKIPPED**: you couldn't do the step. Write why.

For example:

```text
Manual test #426: my results
Tested by: River
Date: 2027-01-02
Step 1: PASS
Step 2: FAIL - the Saturation slider moved when I scrolled over it
Step 3: SKIPPED - no picture opened
Overall: FAIL
What I saw that was different, and anything else I noticed: the column scrolled slowly.
```

## Signing off

When every step is PASS, the `## Manual test` section's box is ticked and filled in:

```markdown
- [x] Manual test passed — run by River on 2027-01-02. Every step matched.
```

The person who ran the test ticks it. An agent may tick it for them, but only from their
written reply with every step PASS, and it says so in a comment on the pull request. An
agent never ticks it on its own run, never turns a FAIL into a PASS, and never drops a step
to make a test pass. Any FAIL or SKIPPED leaves the box empty until the problem is fixed and
the test has been run again.
