"""Issue #447 — every feature and bug PR carries a manual test, the "idiot test".

``scripts/check_manual_test.py`` runs the two GitHub checks in
``.github/workflows/manual-test.yml``: "Manual test written" (the PR's
``## Manual test`` section and its ``docs/manual-tests/<issue>.md`` are
complete) and "Manual test signed off" (the person who ran it ticked the box
with their name and the date). These tests cover its rules. They also keep the
PR template, the manual-test template, the skill and the workflow in step with
the script.

Issue: https://github.com/NRC2021/densilume/issues/447

Run from the repo root:

    python3 -m unittest tests.test_manual_test_rules -v
"""

import importlib.util
import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = REPO_ROOT / "scripts" / "check_manual_test.py"

_spec = importlib.util.spec_from_file_location("check_manual_test", SCRIPT)
check = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check)

#: A complete manual test for issue 426, with two steps.
GOOD_TEST = """# Manual test #426: Scrolling the settings never changes a slider

**How long:** about 5 minutes · **You need:** the app only · **Pull request:** #445

## What this proves

Before, the mouse wheel over a slider changed it. Now the column scrolls.

## Before you start

1. If Lumenosity is open, quit it: press Ctrl+Q.
2. Start the app:

   ```bash
   # a comment line inside the grey box is not a heading
   python3 -m studio
   ```

## Steps

### Step 1 of 2: Open the Edit pane

**Do:** Click `Edit` in the list on the left.

**You should see:** The Edit pane, with the `Adjustments` column on the right.

### Step 2 of 2: Scroll over a slider

**Do:** Put the pointer on the `Saturation` slider and turn the wheel down.

**You should see:** The column moves down; the slider stays at `0`.

## When you are done

Quit the app with Ctrl+Q.

## How to reply

Copy the grey box, fill it in and send it back.

```text
Manual test #426: my results
Tested by:
Date:
Step 1: PASS / FAIL / SKIPPED
Step 2: PASS / FAIL / SKIPPED
Overall: PASS / FAIL
What I saw that was different, and anything else I noticed:
```
"""


def pr_body(kind="feature", issue=426, section=None):
    """A PR body of type ``kind`` closing ``issue``, with ``section`` as its manual test."""
    if section is None:
        section = (
            "Steps: `docs/manual-tests/426.md`\n\n"
            "- [ ] Manual test passed — run by <name> on <YYYY-MM-DD>. Every step matched.\n"
        )
    text = f"# Type: {kind}\n\nCloses #{issue}\n\n## What this does for the user\n\nIt works.\n"
    if section is not False:
        text += f"\n## Manual test\n\n{section}"
    return text + "\nModel: anthropic/claude-opus-5-5\n"


class RepoWithTest:
    """A temporary repository root holding ``docs/manual-tests/<issue>.md``."""

    def __init__(self, files):
        self._dir = tempfile.TemporaryDirectory(dir=_scratch())
        self.root = Path(self._dir.name)
        for name, text in files.items():
            path = self.root / "docs" / "manual-tests" / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")

    def __enter__(self):
        return self.root

    def __exit__(self, *exc):
        self._dir.cleanup()


def _scratch():
    return "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None


class TestFileTests(unittest.TestCase):
    def test_a_complete_test_has_no_problems(self):
        self.assertEqual(check.check_test_file(GOOD_TEST, 426), [])

    def test_an_unfilled_gap_is_a_problem(self):
        text = GOOD_TEST.replace("Quit the app with Ctrl+Q.", "[FILL IN: how to clean up]")
        self.assertTrue(any("FILL IN" in p for p in check.check_test_file(text, 426)))

    def test_the_title_must_name_the_pr_issue(self):
        problems = check.check_test_file(GOOD_TEST, 999)
        self.assertEqual(problems, ["The title names issue #426, but this PR closes #999."])

    def test_a_missing_heading_is_named(self):
        text = GOOD_TEST.replace("## Before you start", "## Setup")
        problems = check.check_test_file(text, 426)
        self.assertTrue(any('"## Before you start"' in p for p in problems), problems)

    def test_headings_out_of_order_are_a_problem(self):
        proves = "## What this proves\n\nBefore, the mouse wheel over a slider changed it. Now the column scrolls.\n\n"
        self.assertIn(proves, GOOD_TEST)
        moved = GOOD_TEST.replace(proves, "")
        moved = moved[: moved.index("## Steps")] + proves + moved[moved.index("## Steps"):]
        self.assertTrue(any("in this order" in p for p in check.check_test_file(moved, 426)))

    def test_a_step_without_what_you_should_see_is_a_problem(self):
        text = GOOD_TEST.replace(
            "**You should see:** The column moves down; the slider stays at `0`.", ""
        )
        self.assertEqual(
            check.check_test_file(text, 426),
            ['Step 2 has no "**You should see:**" line with text after it.'],
        )

    def test_an_empty_do_line_is_a_problem(self):
        text = GOOD_TEST.replace("**Do:** Click `Edit` in the list on the left.", "**Do:**")
        self.assertEqual(
            check.check_test_file(text, 426),
            ['Step 1 has no "**Do:**" line with text after it.'],
        )

    def test_steps_must_be_numbered_in_order_with_the_right_total(self):
        text = GOOD_TEST.replace("### Step 2 of 2:", "### Step 3 of 3:")
        problems = check.check_test_file(text, 426)
        self.assertTrue(any('should be "### Step 2 of 2' in p for p in problems), problems)

    def test_the_reply_box_needs_a_line_for_every_step(self):
        text = GOOD_TEST.replace("Step 2: PASS / FAIL / SKIPPED\n", "")
        self.assertEqual(
            check.check_test_file(text, 426), ["The reply box has no line for step 2."]
        )

    def test_the_reply_box_needs_tested_by_date_and_overall(self):
        text = GOOD_TEST.replace("Tested by:\n", "").replace("Overall: PASS / FAIL\n", "")
        problems = check.check_test_file(text, 426)
        self.assertIn('The reply box has no "Tested by:" line.', problems)
        self.assertIn('The reply box has no "Overall:" line.', problems)

    def test_a_reply_without_a_grey_box_is_a_problem(self):
        head = GOOD_TEST[: GOOD_TEST.index("```text")]
        problems = check.check_test_file(head, 426)
        self.assertTrue(any("grey box" in p for p in problems), problems)

    def test_template_comments_are_ignored(self):
        text = GOOD_TEST.replace(
            "## Steps\n", "## Steps\n\n<!-- [FILL IN: notes for the writer] -->\n"
        )
        self.assertEqual(check.check_test_file(text, 426), [])


class WrittenCheckTests(unittest.TestCase):
    def test_a_feature_pr_with_a_complete_test_passes(self):
        with RepoWithTest({"426.md": GOOD_TEST}) as root:
            passed, messages = check.check_written(pr_body(), ["type: feature"], False, root)
        self.assertTrue(passed, messages)

    def test_a_bug_pr_without_the_file_fails_and_says_how_to_fix_it(self):
        with RepoWithTest({}) as root:
            passed, messages = check.check_written(pr_body("bug"), ["type: bug"], False, root)
        self.assertFalse(passed)
        self.assertIn("docs/manual-tests/426.md is missing", messages[0])
        self.assertIn("/idiot-test", messages[0])

    def test_a_pr_without_the_section_fails(self):
        with RepoWithTest({"426.md": GOOD_TEST}) as root:
            passed, messages = check.check_written(
                pr_body(section=False), ["type: feature"], False, root
            )
        self.assertFalse(passed)
        self.assertIn('no "## Manual test" section', messages[0])

    def test_an_incomplete_file_fails_with_its_problems(self):
        with RepoWithTest({"426.md": GOOD_TEST.replace("Overall: PASS / FAIL\n", "")}) as root:
            passed, messages = check.check_written(pr_body(), ["type: feature"], False, root)
        self.assertFalse(passed)
        self.assertEqual(
            messages, ['docs/manual-tests/426.md: The reply box has no "Overall:" line.']
        )

    def test_a_pr_without_closes_fails(self):
        body = pr_body().replace("Closes #426", "Part of #251")
        with RepoWithTest({"426.md": GOOD_TEST}) as root:
            passed, _messages = check.check_written(body, ["type: feature"], False, root)
        self.assertFalse(passed)

    def test_docs_chore_and_performance_prs_need_none(self):
        with RepoWithTest({}) as root:
            for kind in ("docs", "chore", "performance"):
                with self.subTest(kind=kind):
                    passed, _ = check.check_written(
                        pr_body(kind, section=False), [f"type: {kind}"], False, root
                    )
                    self.assertTrue(passed)

    def test_the_type_line_counts_when_there_is_no_label(self):
        with RepoWithTest({}) as root:
            passed, _ = check.check_written(pr_body("bug"), [], False, root)
        self.assertFalse(passed)

    def test_a_draft_is_checked_when_it_leaves_draft(self):
        with RepoWithTest({}) as root:
            passed, messages = check.check_written(pr_body(), ["type: feature"], True, root)
        self.assertTrue(passed)
        self.assertIn("draft", messages[0])

    def test_not_applicable_needs_a_real_reason(self):
        with RepoWithTest({}) as root:
            short = pr_body(section="Not applicable: none\n")
            self.assertFalse(check.check_written(short, ["type: bug"], False, root)[0])
            reason = pr_body(section="Not applicable: the fix only changes how two tests wait.\n")
            self.assertTrue(check.check_written(reason, ["type: bug"], False, root)[0])


class SignedOffCheckTests(unittest.TestCase):
    def signed(self, box):
        return check.check_signed_off(
            pr_body(section=f"Steps: `docs/manual-tests/426.md`\n\n{box}\n"),
            ["type: feature"],
            False,
        )

    def test_an_empty_box_waits_for_the_tester(self):
        passed, messages = self.signed(
            "- [ ] Manual test passed — run by <name> on <YYYY-MM-DD>. Every step matched."
        )
        self.assertFalse(passed)
        self.assertIn("Waiting for", messages[0])

    def test_a_name_and_date_without_the_tick_still_wait(self):
        passed, messages = self.signed(
            "- [ ] Manual test passed — run by River on 2027-01-02. Every step matched."
        )
        self.assertFalse(passed)
        self.assertIn("Waiting for", messages[0])

    def test_a_ticked_box_with_a_name_and_date_passes(self):
        passed, messages = self.signed(
            "- [x] Manual test passed — run by River on 2027-01-02. Every step matched."
        )
        self.assertTrue(passed, messages)
        self.assertEqual(messages, ["Manual test passed: run by River on 2027-01-02."])

    def test_a_box_ticked_on_the_website_passes(self):
        # GitHub's website sends the edited body back with Windows line ends.
        body = pr_body(
            section="Steps: `docs/manual-tests/426.md`\n\n"
            "- [x] Manual test passed — run by River on 2027-01-02. Every step matched.\n"
        ).replace("\n", "\r\n")
        self.assertTrue(check.check_signed_off(body, ["type: feature"], False)[0])
        with RepoWithTest({"426.md": GOOD_TEST.replace("\n", "\r\n")}) as root:
            self.assertTrue(check.check_written(body, ["type: feature"], False, root)[0])

    def test_a_plain_hyphen_works_as_well_as_the_dash(self):
        passed, _ = self.signed(
            "- [X] Manual test passed - run by Luz on 2027-01-02. Every step matched."
        )
        self.assertTrue(passed)

    def test_a_ticked_box_still_holding_placeholders_fails(self):
        for box in (
            "- [x] Manual test passed — run by <name> on <YYYY-MM-DD>. Every step matched.",
            "- [x] Manual test passed — run by River on 2027-13-45. Every step matched.",
            "- [x] Manual test passed — run by FILL IN on 2027-01-02. Every step matched.",
        ):
            with self.subTest(box=box):
                self.assertFalse(self.signed(box)[0])

    def test_a_missing_box_fails(self):
        self.assertFalse(self.signed("Tested, looks fine.")[0])

    def test_not_applicable_needs_the_no_manual_test_needed_box(self):
        section = "Not applicable: the fix only changes how two tests wait.\n\n"
        body = pr_body(section=section + "- [x] Manual test passed — run by River on 2027-01-02.\n")
        self.assertFalse(check.check_signed_off(body, ["type: bug"], False)[0])
        body = pr_body(section=section + "- [x] No manual test needed — agreed by Luz on 2027-01-02.\n")
        self.assertTrue(check.check_signed_off(body, ["type: bug"], False)[0])

    def test_docs_and_chore_prs_have_nothing_to_sign_off(self):
        passed, _ = check.check_signed_off(pr_body("chore", section=False), ["type: chore"], False)
        self.assertTrue(passed)


class ScriptTests(unittest.TestCase):
    def test_main_reads_the_pr_from_the_environment_and_exits_nonzero_when_not_signed(self):
        env = {
            "PR_BODY": pr_body(),
            "PR_LABELS": '["type: feature", "UX"]',
            "PR_DRAFT": "false",
            "GITHUB_STEP_SUMMARY": "",
        }
        with mock.patch.dict(os.environ, env), mock.patch("builtins.print") as printed:
            self.assertEqual(check.main(["signed-off"]), 1)
        self.assertTrue(printed.call_args_list[0].args[0].startswith("::error title=Manual test signed off::"))

    def test_the_file_mode_says_complete(self):
        with RepoWithTest({"426.md": GOOD_TEST}) as root, mock.patch("builtins.print") as printed:
            code = check.main(["file", str(root / "docs" / "manual-tests" / "426.md"), "426"])
        self.assertEqual(code, 0)
        self.assertEqual(printed.call_args_list[-1].args[0], "complete")


class InStepTests(unittest.TestCase):
    """The templates, the skill and the workflow say what the script checks."""

    def test_the_template_is_complete_once_its_gaps_are_filled(self):
        template = (REPO_ROOT / "docs" / "manual-tests" / "TEMPLATE.md").read_text(encoding="utf-8")
        self.assertTrue(any("FILL IN" in p for p in check.check_test_file(template, 426)))
        filled = re.sub(r"\[FILL IN: issue number\]", "426", template)
        filled = re.sub(r"\[FILL IN:[^\]]*\]", "filled in", filled)
        self.assertEqual(check.check_test_file(filled, 426), [])

    def test_the_pr_template_section_is_what_the_checks_read(self):
        template = (REPO_ROOT / ".github" / "pull_request_template.md").read_text(encoding="utf-8")
        text = check.section(template, check.PR_SECTION)
        self.assertIsNotNone(text, "the PR template has no ## Manual test section")
        box = next(line for line in text.splitlines() if "Manual test passed" in line)
        ticked = box.replace("[ ]", "[x]").replace("<name>", "River").replace("<YYYY-MM-DD>", "2027-01-02")
        body = pr_body(section=text.replace(box, ticked))
        self.assertTrue(check.check_signed_off(body, ["type: feature"], False)[0])
        self.assertFalse(check.check_signed_off(pr_body(section=text), ["type: feature"], False)[0])
        self.assertIn("No manual test needed — agreed by <name> on <YYYY-MM-DD>.", template)

    def test_the_workflow_runs_both_checks_on_every_pr_change(self):
        workflow = (REPO_ROOT / ".github" / "workflows" / "manual-test.yml").read_text(encoding="utf-8")
        for text in (
            "name: Manual test written",
            "name: Manual test signed off",
            "python3 scripts/check_manual_test.py written",
            "python3 scripts/check_manual_test.py signed-off",
            "PR_BODY: ${{ github.event.pull_request.body }}",
        ):
            with self.subTest(text=text):
                self.assertIn(text, workflow)
        self.assertRegex(workflow, r"types: \[[^\]]*\bedited\b[^\]]*\bsynchronize\b")
        # The body never reaches a shell command line.
        self.assertNotRegex(workflow, r"run:.*github\.event\.pull_request\.body")
        # A cancelled run shows as a failed check on the PR (seen on PR #448,
        # where opening it with three labels cancelled three runs).
        self.assertNotIn("cancel-in-progress", workflow)

    def test_the_skill_is_shared_and_points_at_the_template(self):
        skill = (REPO_ROOT / ".claude" / "skills" / "idiot-test" / "SKILL.md").read_text(encoding="utf-8")
        self.assertTrue(skill.startswith("---\nname: idiot-test\n"))
        for text in ("docs/manual-tests/TEMPLATE.md", "scripts/check_manual_test.py file",
                     "Manual test passed — run by <name> on <YYYY-MM-DD>."):
            with self.subTest(text=text):
                self.assertIn(text, skill)


if __name__ == "__main__":
    unittest.main()
