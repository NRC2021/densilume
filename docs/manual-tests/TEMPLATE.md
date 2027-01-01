# Manual test #[FILL IN: issue number]: [FILL IN: what this proves, in a few plain words]

<!--
Written with the /idiot-test skill (.claude/skills/idiot-test/SKILL.md). Save it as
docs/manual-tests/<issue>.md. Keep every heading exactly as it is: a GitHub check reads them.
Replace every [FILL IN: …] and delete these comments. The check lists anything left to do:
    python3 scripts/check_manual_test.py file docs/manual-tests/<issue>.md <issue>
-->

**How long:** about [FILL IN: number] minutes · **You need:** [FILL IN: for example "the app only", or "the scanner, switched on, with a strip of colour negatives in the film holder"] · **Pull request:** #[FILL IN: PR number]

## What this proves

[FILL IN: two or three plain sentences. What was wrong or missing before, and what you will see working once this change is in. No file names and no code words.]

## Before you start

<!-- Start from a known state. Say what to close, how to start the version being tested (the exact command, in a grey box), which window appears, and where any file they need is. Say when a scratch home folder keeps their own settings safe. -->

1. [FILL IN: for example "If Lumenosity is open, quit it: press Ctrl+Q."]
2. [FILL IN: the exact command that starts the version being tested, in a grey box, and what appears when it has started.]
3. [FILL IN: any file you need, and exactly where it is.]

## Steps

<!-- One action per step, 3 to 10 steps. Each step has a "Do:" and a "You should see:" line. Quote every button, menu item and label exactly as the app shows it, in `backticks`, and say where it is on the screen. Include the step that shows the reported problem is gone, or the new thing working. -->

### Step 1 of 2: [FILL IN: short name of this step]

**Do:** [FILL IN: one action. Say where on the screen it is, and quote the button or menu text exactly, in `backticks`.]

**You should see:** [FILL IN: what is on the screen when it worked, specific enough that nobody has to guess. Give numbers when there are numbers.]

### Step 2 of 2: [FILL IN: short name of this step]

**Do:** [FILL IN: one action.]

**You should see:** [FILL IN: what is on the screen when it worked.]

## When you are done

[FILL IN: how to put things back, for example "Quit the app with Ctrl+Q." Write "Nothing to clean up." if there is nothing.]

## How to reply

Copy everything in the grey box below. After each step number, keep one word: **PASS**, **FAIL** or **SKIPPED**. Then send it back in the chat, or as a comment on the pull request.

- **PASS:** you saw what "You should see" describes.
- **FAIL:** you saw something else. After the word, write what you saw instead.
- **SKIPPED:** you could not do the step. After the word, write why.

```text
Manual test #[FILL IN: issue number]: my results
Tested by:
Date:
Step 1: PASS / FAIL / SKIPPED
Step 2: PASS / FAIL / SKIPPED
Overall: PASS / FAIL
What I saw that was different, and anything else I noticed:
```

When every step is PASS, the pull request's "Manual test passed" box gets ticked with your name and today's date. You can tick it yourself, or send the reply above and the agent ticks it for you.
