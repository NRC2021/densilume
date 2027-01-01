#!/usr/bin/env python3
"""Check a pull request's manual test, the "idiot test" (issue #447).

Every feature or bug PR carries a manual test: ``docs/manual-tests/<issue>.md``,
written with the ``/idiot-test`` skill (``.claude/skills/idiot-test/SKILL.md``).
It tells a person, step by step, what to do in the running app and what they
should see, so that they can confirm with their own eyes that the issue's goal
is met, and it ends with the exact reply to send back.

Two GitHub checks use this script (``.github/workflows/manual-test.yml``):

- ``written``: a feature or bug PR has a ``## Manual test`` section, and its
  manual-test file is complete (or the section says ``Not applicable:`` with a
  reason).
- ``signed-off``: the person who ran the test ticked the "Manual test passed"
  box in that section with their name and the date (or a co-owner ticked the
  "No manual test needed" box).

Docs, chore and performance PRs need no manual test, and a draft PR is checked
when it leaves draft. The workflow passes the PR in environment variables,
never on a command line: ``PR_BODY``, ``PR_LABELS`` (a JSON list of label
names) and ``PR_DRAFT`` (``true`` or ``false``).

Check one file by hand before committing it::

    python3 scripts/check_manual_test.py file docs/manual-tests/426.md 426

Stdlib only. Tests: ``python3 -m unittest tests.test_manual_test_rules -v``.

Issue: https://github.com/NRC2021/densilume/issues/447
"""

import datetime
import json
import os
import re
import sys
from pathlib import Path

#: PR types that need a manual test.
NEEDS_MANUAL_TEST = ("feature", "bug")

#: Where the manual tests live, relative to the repository root.
TESTS_DIR = Path("docs") / "manual-tests"

#: The PR body's section, and the headings every manual-test file has, in order.
PR_SECTION = "Manual test"
REQUIRED_SECTIONS = ("What this proves", "Before you start", "Steps", "How to reply")

#: Every gap the template leaves is marked with this text.
PLACEHOLDER = "FILL IN"

#: A "Not applicable:" reason must say something.
MIN_REASON_LENGTH = 20

_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
_TITLE = re.compile(r"^# Manual test #(\d+): \S")
_STEP = re.compile(r"^### Step (\d+) of (\d+): \S")
_CLOSES = re.compile(r"(?im)^\s*(?:closes|fixes|resolves)\s+#(\d+)\b")
_TYPE_LINE = re.compile(r"(?im)^#\s*Type:\s*([a-z]+)")
_NOT_APPLICABLE = re.compile(r"(?im)^\s*Not applicable:\s*(.*)$")
_DASH = r"\s*[—–-]+\s*"
_PASSED_BOX = re.compile(
    r"(?im)^\s*[-*]\s*\[(?P<tick>[ xX])\]\s*Manual test passed" + _DASH
    + r"run by\s+(?P<name>.+?)\s+on\s+(?P<date>\S+?)\.?(?:\s|$)"
)
_NOT_NEEDED_BOX = re.compile(
    r"(?im)^\s*[-*]\s*\[(?P<tick>[ xX])\]\s*No manual test needed" + _DASH
    + r"agreed by\s+(?P<name>.+?)\s+on\s+(?P<date>\S+?)\.?(?:\s|$)"
)
_MARKER = re.compile(r"\*\*(Do|You should see):\*\*")


def strip_comments(text):
    """``text`` without its HTML comments (template notes), with plain line ends.

    A PR body edited on GitHub's website (ticking a box, for one) comes back
    with Windows line ends.
    """
    return _COMMENT.sub("", (text or "").replace("\r\n", "\n"))


def pr_type(body, labels):
    """The PR's type from its ``type:`` label, else from its ``# Type:`` line."""
    for label in labels or ():
        if label.lower().startswith("type:"):
            return label.split(":", 1)[1].strip().lower()
    match = _TYPE_LINE.search(strip_comments(body))
    return match.group(1).lower() if match else None


def closed_issue(body):
    """The issue number in the PR's first ``Closes #<n>`` line, or None."""
    match = _CLOSES.search(strip_comments(body))
    return int(match.group(1)) if match else None


def section(text, heading, level=2):
    """The text under ``heading`` (a level-``level`` heading), or None."""
    marks = "#" * level
    lines = strip_comments(text).splitlines()
    in_fence = False
    for index, line in enumerate(lines):
        if line.lstrip().startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence or line.strip() != f"{marks} {heading}":
            continue
        body = []
        in_fence = False
        for rest in lines[index + 1:]:
            if rest.lstrip().startswith("```"):
                in_fence = not in_fence
            elif not in_fence and re.match(r"#{1,%d} " % level, rest):
                break  # the next heading of this level or higher
            body.append(rest)
        return "\n".join(body)
    return None


def _h2_headings(text):
    in_fence = False
    found = []
    for line in text.splitlines():
        if line.lstrip().startswith("```"):
            in_fence = not in_fence
        elif not in_fence and line.startswith("## "):
            found.append(line[3:].strip())
    return found


def _marker_texts(block):
    """``{"Do": text, "You should see": text}`` for one step's block."""
    texts = {}
    matches = list(_MARKER.finditer(block))
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(block)
        texts.setdefault(match.group(1), block[match.end():end].strip())
    return texts


def check_test_file(text, issue):
    """Problems with one manual-test file, in plain words (empty when it is complete)."""
    text = strip_comments(text)
    problems = []
    if PLACEHOLDER in text:
        problems.append(
            f'It still has "{PLACEHOLDER}" gaps from the template. Replace every one.'
        )
    lines = [line for line in text.splitlines() if line.strip()]
    title = _TITLE.match(lines[0]) if lines else None
    if not title:
        problems.append('The first line must be "# Manual test #<issue>: <what it proves>".')
    elif issue is not None and int(title.group(1)) != issue:
        problems.append(
            f"The title names issue #{title.group(1)}, but this PR closes #{issue}."
        )
    headings = _h2_headings(text)
    missing = [name for name in REQUIRED_SECTIONS if name not in headings]
    if missing:
        problems.append(
            "These headings are missing: "
            + ", ".join(f'"## {name}"' for name in missing)
            + ". Keep every heading of the template exactly as it is."
        )
    else:
        order = [headings.index(name) for name in REQUIRED_SECTIONS]
        if order != sorted(order):
            problems.append(
                "The headings must come in this order: "
                + ", ".join(f'"## {name}"' for name in REQUIRED_SECTIONS) + "."
            )
    for name in REQUIRED_SECTIONS:
        body = section(text, name)
        if body is not None and not body.strip():
            problems.append(f'"## {name}" is empty.')
    steps_text = section(text, "Steps")
    count = 0
    if steps_text is not None:
        count, step_problems = _check_steps(steps_text)
        problems.extend(step_problems)
    reply = section(text, "How to reply")
    if reply is not None and count:
        problems.extend(_check_reply(reply, count))
    return problems


def _check_steps(steps_text):
    problems = []
    blocks = []
    in_fence = False
    for line in steps_text.splitlines():
        if line.lstrip().startswith("```"):
            in_fence = not in_fence
        if not in_fence and line.startswith("### "):
            blocks.append([line])
        elif blocks:
            blocks[-1].append(line)
    if not blocks:
        return 0, ['"## Steps" has no steps. Each starts with "### Step 1 of <n>: <name>".']
    total = len(blocks)
    for number, block in enumerate(blocks, start=1):
        heading = _STEP.match(block[0])
        if not heading:
            problems.append(
                f'"{block[0].strip()}" is not a step heading. Write "### Step {number} of {total}: <name>".'
            )
            continue
        if (int(heading.group(1)), int(heading.group(2))) != (number, total):
            problems.append(
                f'"{block[0].strip()}" should be "### Step {number} of {total}: …": '
                "steps are numbered 1, 2, 3 … and each says how many there are."
            )
        texts = _marker_texts("\n".join(block[1:]))
        for marker in ("Do", "You should see"):
            if not texts.get(marker):
                problems.append(f'Step {number} has no "**{marker}:**" line with text after it.')
    return total, problems


def _check_reply(reply, count):
    fence = re.search(r"```[a-z]*\n(.*?)```", reply, re.DOTALL)
    if not fence:
        return ['"## How to reply" needs the reply in a grey box (a ``` block) to copy.']
    block = fence.group(1)
    problems = []
    for label in ("Tested by:", "Date:"):
        if not re.search(r"(?m)^" + re.escape(label), block):
            problems.append(f'The reply box has no "{label}" line.')
    absent = [str(n) for n in range(1, count + 1) if not re.search(rf"(?m)^Step {n}:", block)]
    if absent:
        problems.append("The reply box has no line for step " + ", ".join(absent) + ".")
    if not re.search(r"(?m)^Overall:", block):
        problems.append('The reply box has no "Overall:" line.')
    return problems


def _needs_check(body, labels, draft):
    """``(False, why)`` when the PR needs no manual test now, else ``(True, None)``."""
    if draft:
        return False, "This PR is a draft: its manual test is checked when it leaves draft."
    kind = pr_type(body, labels)
    if kind not in NEEDS_MANUAL_TEST:
        return False, f"A {kind or 'PR without a type'} PR needs no manual test."
    return True, None


def check_written(body, labels, draft, root):
    """``(passed, messages)`` for the "Manual test written" check."""
    needed, why = _needs_check(body, labels, draft)
    if not needed:
        return True, [why]
    issue = closed_issue(body)
    if issue is None:
        return False, ['The PR body has no "Closes #<issue>" line, so the manual test can\'t be found.']
    text = section(body, PR_SECTION)
    if text is None:
        return False, [
            f'The PR body has no "## {PR_SECTION}" section. Copy it from '
            ".github/pull_request_template.md and write the test with /idiot-test."
        ]
    not_applicable = _NOT_APPLICABLE.search(text)
    if not_applicable:
        reason = not_applicable.group(1).strip()
        if len(reason) < MIN_REASON_LENGTH:
            return False, ['"Not applicable:" needs a reason: one sentence on why nothing in the app can show this change.']
        return True, [f"No manual test: {reason}"]
    path = Path(root) / TESTS_DIR / f"{issue}.md"
    relative = (TESTS_DIR / f"{issue}.md").as_posix()
    if not path.is_file():
        return False, [
            f"{relative} is missing. Write it with the /idiot-test skill and commit it on this branch."
        ]
    problems = check_test_file(path.read_text(encoding="utf-8"), issue)
    if problems:
        return False, [f"{relative}: {problem}" for problem in problems]
    return True, [f"{relative} is complete."]


def _box(pattern, text):
    match = pattern.search(text)
    if not match:
        return None
    name, date = match.group("name").strip(), match.group("date").strip().rstrip(".")
    filled = (
        match.group("tick").lower() == "x"
        and name
        and PLACEHOLDER not in name.upper()
        and not re.search(r"[<>\[\]()]", name)
    )
    try:
        datetime.date.fromisoformat(date)
    except ValueError:
        filled = False
    return match, bool(filled), name, date


def check_signed_off(body, labels, draft):
    """``(passed, messages)`` for the "Manual test signed off" check."""
    needed, why = _needs_check(body, labels, draft)
    if not needed:
        return True, [why]
    text = section(body, PR_SECTION)
    if text is None:
        return False, [f'The PR body has no "## {PR_SECTION}" section, so there is nothing to sign off.']
    if _NOT_APPLICABLE.search(text):
        box, label, verb = _box(_NOT_NEEDED_BOX, text), "No manual test needed", "agreed by"
    else:
        box, label, verb = _box(_PASSED_BOX, text), "Manual test passed", "run by"
    if box is None:
        return False, [
            f'The "## {PR_SECTION}" section has no "{label}" box. Copy it from '
            ".github/pull_request_template.md."
        ]
    _match, filled, name, date = box
    if not filled:
        return False, [
            f'Waiting for the "{label}" box: the person who ran the test ticks it and writes '
            f'"{verb} <their name> on <YYYY-MM-DD>". Ticking it re-runs this check.'
        ]
    return True, [f"{label}: {verb} {name} on {date}."]


def _emit(passed, messages, title):
    kind = "notice" if passed else "error"
    for message in messages:
        print(f"::{kind} title={title}::{message}")
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as handle:
            handle.write(f"### {title}: {'passed' if passed else 'not yet'}\n\n")
            handle.writelines(f"- {message}\n" for message in messages)
            handle.write(
                "\nThe rule and how to fix it: docs/manual-tests/README.md (issue #447).\n"
            )


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    mode = argv[0] if argv else ""
    if mode == "file" and len(argv) == 3:
        problems = check_test_file(Path(argv[1]).read_text(encoding="utf-8"), int(argv[2]))
        for problem in problems:
            print(problem)
        print("complete" if not problems else f"{len(problems)} problem(s)")
        return 0 if not problems else 1
    body = os.environ.get("PR_BODY", "")
    try:
        labels = json.loads(os.environ.get("PR_LABELS") or "[]") or []
    except ValueError:
        labels = []
    draft = os.environ.get("PR_DRAFT", "false").lower() == "true"
    root = Path(__file__).resolve().parent.parent
    if mode == "written":
        passed, messages = check_written(body, labels, draft, root)
        _emit(passed, messages, "Manual test written")
    elif mode == "signed-off":
        passed, messages = check_signed_off(body, labels, draft)
        _emit(passed, messages, "Manual test signed off")
    else:
        print("usage: check_manual_test.py written | signed-off | file <path> <issue>")
        return 2
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
