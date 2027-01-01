---
name: idiot-test
description: Write the manual test (the "idiot test") for a feature or bug, as step-by-step instructions anyone can follow in the running app. It says what to click, what they should see at each step, and exactly what to send back, so a person can confirm with their own eyes that the issue's goal is met. Use it for /idiot-test <issue>, for every feature or bug PR (a GitHub check requires it), and every time you hand River or Luz something to try in the app.
---

# /idiot-test

A manual test proves the **goal** of a feature or bug, not the code. A person opens the running
app, follows numbered steps, and sees the fix or the new feature working. River named it the
"idiot test": it must be so clear that nobody, River and Luz included, has to guess what to do,
where to look, or how to answer. The rule, the checks and how to reply are in
`docs/manual-tests/README.md` (issue #447).

Use it:

- for **every feature or bug PR**. The GitHub checks "Manual test written" and "Manual test
  signed off" fail without it;
- **every time you give River or Luz something to try in the app**, even without a PR. That
  covers a check of a branch, a by-hand box on an issue, or a look at a fix before it is
  pushed. Give it in this form without being asked;
- when the user types `/idiot-test <issue>`.

Docs, chore and performance PRs need no manual test.

## 1. Find out what has to be seen

Read these, all of them:

- **The issue**, `gh issue view <issue>`: "What this does for the user" and the `## Tests`
  boxes, especially the `(by hand)` ones. Each `(by hand)` box becomes at least one step.
- **The change**: the PR's diff, or the branch's commits against `main`.
- **The exact words on the screen**: find every button, menu item, label, tooltip and
  message in the code (`grep -rn` in `studio/`), and check it against `docs/USER_MANUAL.md`.
  Never write a label from memory.

Then write down, in one sentence, what a person must see to believe the issue is solved. That
sentence becomes "What this proves".

## 2. Write `docs/manual-tests/<issue>.md`

Copy `docs/manual-tests/TEMPLATE.md` to `docs/manual-tests/<issue>.md`. Fill in every
`[FILL IN: …]`, delete the template's comments, and keep every heading exactly as it is.

**Rules for clear steps**:

1. **One action per step.** Use 3 to 10 steps. Split "open the file and pick Kodachrome"
   into two steps.
2. **Say where on the screen.** For example "in the list on the left", "the column on the
   right headed `Adjustments`", "the menu button at the top right (three lines)".
3. **Quote every word the app shows exactly**, in `backticks`, with the same capitals and
   punctuation: `Open Files…`, `Film profile`, `Kodachrome`. Spell out keys: `Ctrl+8`.
4. **"You should see" is something visible, and specific.** Write "the slider stays at
   `0.00` and the column moves down", never "it works" or "it looks right". Give the number
   when there is one.
5. **Include the step that matters.** For a bug, repeat what used to go wrong and show that it
   doesn't any more. For a feature, use the new thing the way the issue describes. If the fix
   is risky, add one step to check that the thing next to it still works.
6. **Start from a known state.** "Before you start" names what to close, gives the exact
   command that starts the version being tested in a grey box to copy, says what window
   appears, and names any file needed and exactly where it is. If the test could change the
   tester's own settings, presets or archive, start the app with a scratch home folder and
   say so. If it needs the scanner, say how to tell it is ready: switched on with a solid
   green light, and no other scanning program open.
7. **Plain words only.** Leave out code names, op ids, class names and file paths, except a
   path the tester must type or open.
8. **Say how long it takes** (the "How long" line) and what is needed (the "You need" line).
9. **The reply box lists every step.** Keep the template's `Tested by:`, `Date:`,
   `Step <n>:` and `Overall:` lines, one `Step` line per step.

## 3. Check it

- Run `python3 scripts/check_manual_test.py file docs/manual-tests/<issue>.md <issue>`. It
  lists anything missing and prints `complete` when nothing is.
- Check every "You should see" against the code, or try it yourself off-screen, so that
  each expected result is really what happens. A manual test that fails because the test is
  wrong wastes the tester's time.

## 4. Put it in the PR

- Commit the file on the PR's branch, for example `Manual test for #<issue> (<branch>)`.
- Fill in the PR body's `## Manual test` section from `.github/pull_request_template.md`:
  `Steps: docs/manual-tests/<issue>.md` and the **unticked** box:
  `- [ ] Manual test passed — run by <name> on <YYYY-MM-DD>. Every step matched.`
- **When nothing in the app can show the change**, replace the Steps line with
  `Not applicable: <one sentence on why>`, and the box with
  `- [ ] No manual test needed — agreed by <name> on <YYYY-MM-DD>.` A co-owner ticks it.

## 5. Hand it to the tester

When you ask River or Luz to run it, put **the whole test in your message**, not only a link:
the "How long" and "You need" line, "What this proves", "Before you start" with the command
ready to copy, every step, and the reply box last. Then say in one sentence what to do with the
reply: paste it back in the chat, or as a comment on the pull request.

If they would rather watch, do the steps yourself while they watch. You might share the screen
through the desktop app's computer use, or start the app on a broadway display and give them
the browser address. Say each step out loud before you do it. They still fill in the reply box
from what they saw.

## 6. After the reply

- **Every step PASS:** tick the PR's box with their name and the date of the run. Write
  `run by River on 2027-01-02`, not your own name. Then add a PR comment that quotes their
  reply. Ticking the box re-runs "Manual test signed off".
- **Any FAIL or SKIPPED:** leave the box empty. Fix the code or the test. If the test was
  wrong, say so and correct it. Then ask for the test again.

**Never** tick the box on your own run. **Never** turn a FAIL into a PASS. **Never** drop or
soften a step to make a test pass.
