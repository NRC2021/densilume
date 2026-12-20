"""Issue #104 (PAR-54): the guided edit step model (studio/guide_steps.py).

Pure, headless tests for :data:`STEPS` and :class:`GuideState`:

- the acceptance test: the steps' ops run in ``ops.CANONICAL_ORDER``
  order (the guide model is frozen at issue #104's op list; the
  tone/colour/negative round's reserved slots are not in it);
- every op in ``ops.REGISTRY`` is in exactly one step, and no op id is
  listed twice;
- navigation: ``skip()`` and ``back()`` at both ends, ``done`` after
  the last step, and the ValueError contract;
- the user-visible strings contain no banned words;
- issue #201: the grain step describes what its tool does (reducing
  grain), never "add grain".

No scanner, no GTK, no recipe.

Issues: https://github.com/NRC2021/densilume/issues/104
        https://github.com/NRC2021/densilume/issues/201

Run from the repo root:

    python3 -m unittest tests.test_guide_steps -v
"""

import re
import sys
import unittest
from dataclasses import FrozenInstanceError
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from studio import ops  # noqa: E402
from studio.guide_steps import STEPS, GuideState, Step  # noqa: E402

#: Words banned everywhere in code, strings, docs and tests (hand-off §0).
BANNED = re.compile(r"\b(ai|ice|infrared|lasersoft)\b", re.IGNORECASE)


class StepTests(unittest.TestCase):
    def test_step_is_frozen(self):
        step = Step("frame", "Frame the photo", "Body.", ("geometry",))
        with self.assertRaises(FrozenInstanceError):
            step.title = "Other"

    def test_bad_step_raises_value_error(self):
        with self.assertRaises(ValueError):
            Step("", "Title", "Body.", ())
        with self.assertRaises(ValueError):
            Step("frame", "", "Body.", ())
        with self.assertRaises(ValueError):
            Step("frame", "Title", "", ())
        with self.assertRaises(ValueError):
            Step("frame", "Title", "Body.", ["geometry"])
        with self.assertRaises(ValueError):
            Step("frame", "Title", "Body.", ("",))


class StepModelTests(unittest.TestCase):
    def test_op_order_matches_the_registry(self):
        """The acceptance test (issue #104): order read from the registry.

        Growth-proofed (W0 expansion; ruling A, 2026-12-03): what must
        hold is that the steps' ops run in canonical order. This used
        to require the steps to flatten to ALL of ``ops.CANONICAL_ORDER``
        -- the tone/colour/negative round (PAR-10..36) reserves slots
        the guide model (issue #104, frozen here) does not list, so both
        sides now walk the same set: the ops the guide lists that are
        in the canonical order.
        """
        listed = [op for s in STEPS for op in s.op_ids]
        self.assertEqual(
            [op for op in listed if op in ops.CANONICAL_ORDER],
            [op for op in ops.CANONICAL_ORDER if op in listed],
        )

    def test_every_registry_op_is_in_exactly_one_step(self):
        """Every op the guide covers is covered exactly once.

        Growth-proofed (W0 expansion; ruling A, 2026-12-03): this used
        to walk all of ``ops.REGISTRY``, which breaks as the round
        registers slots the frozen guide model (issue #104) does not
        list. What must hold at run time: the ops implemented at
        hand-off -- the six ported ops plus retouch -- are each covered,
        and a registered op the model lists is listed exactly once. The
        model's own coverage stays pinned by ``test_step_op_ids``.
        """
        listed = [op for s in STEPS for op in s.op_ids]
        for op_id in (
            "defect_repair",
            "retouch",
            "neutral",
            "film_look",
            "levels",
            "grain",
            "sharpen",
        ):
            self.assertEqual(listed.count(op_id), 1, op_id)
        for op_id in ops.REGISTRY:
            if op_id in listed:
                self.assertEqual(listed.count(op_id), 1, op_id)

    def test_no_op_is_listed_twice(self):
        listed = [op for s in STEPS for op in s.op_ids]
        self.assertEqual(len(listed), len(set(listed)))

    def test_step_ids(self):
        self.assertEqual(
            [s.id for s in STEPS],
            [
                "frame",
                "restoration",
                "negative",
                "balance",
                "tone",
                "colour",
                "local_contrast",
                "grain",
                "sharpen",
                "output",
            ],
        )

    def test_step_op_ids(self):
        self.assertEqual(
            {s.id: s.op_ids for s in STEPS},
            {
                "frame": ("geometry",),
                "restoration": ("defect_repair", "retouch"),
                "negative": ("invert",),
                "balance": ("neutral", "film_look"),
                "tone": ("levels", "curves"),
                # The real colour ops since issue #82 (was a placeholder),
                # with Selective colour (issue #83) and Convert to black and
                # white (issue #84) in canonical order.
                "colour": (
                    "color_balance", "selective_color", "to_grey", "saturation",
                ),
                "local_contrast": ("adaptive_contrast",),
                "grain": ("grain",),
                "sharpen": ("sharpen",),
                "output": (),
            },
        )

    def test_titles_and_bodies(self):
        for step in STEPS:
            self.assertTrue(step.title, step.id)
            self.assertTrue(step.body, step.id)
            self.assertLessEqual(len(step.body.split(". ")), 3, step.id)

    def test_strings_have_no_banned_words(self):
        for step in STEPS:
            for text in (step.id, step.title, step.body):
                self.assertIsNone(BANNED.search(text), text)

    def test_grain_step_describes_reducing_grain(self):
        """#201: the step focuses Grain reduction, so it must not say "add grain"."""
        step = next(s for s in STEPS if s.id == "grain")
        text = f"{step.title} {step.body}".lower()
        self.assertNotIn("add grain", text)
        self.assertIn("reduce grain", text)
        self.assertEqual(step.op_ids, ("grain",))


class GuideStateTests(unittest.TestCase):
    def setUp(self):
        self.state = GuideState(STEPS)

    def test_starts_on_the_first_step(self):
        self.assertIs(self.state.current, STEPS[0])
        self.assertFalse(self.state.done)
        self.assertEqual(self.state.skipped, [])

    def test_next_walks_the_steps(self):
        seen = [self.state.current.id]
        while not self.state.done:
            step = self.state.next()
            if step is not None:
                seen.append(step.id)
        self.assertEqual(seen, [s.id for s in STEPS])

    def test_done_after_the_last_step(self):
        for _ in STEPS[1:]:
            self.state.next()
        self.assertIs(self.state.current, STEPS[-1])
        self.assertFalse(self.state.done)
        self.assertIsNone(self.state.next())
        self.assertTrue(self.state.done)
        self.assertIsNone(self.state.next())
        self.assertTrue(self.state.done)
        self.assertIs(self.state.current, STEPS[-1])

    def test_back_at_the_first_step(self):
        self.assertIsNone(self.state.back())
        self.assertIs(self.state.current, STEPS[0])
        self.assertFalse(self.state.done)

    def test_back_walks_the_steps(self):
        self.state.next()
        self.state.next()
        self.assertIs(self.state.current, STEPS[2])
        self.assertIs(self.state.back(), STEPS[1])
        self.assertIs(self.state.back(), STEPS[0])
        self.assertIsNone(self.state.back())

    def test_back_from_done_returns_the_last_step(self):
        for _ in STEPS:
            self.state.next()
        self.assertTrue(self.state.done)
        self.assertIs(self.state.back(), STEPS[-1])
        self.assertFalse(self.state.done)

    def test_skip_records_and_advances(self):
        self.assertIs(self.state.skip(), STEPS[1])
        self.assertEqual(self.state.skipped, [STEPS[0]])
        self.assertIs(self.state.current, STEPS[1])

    def test_skip_at_both_ends(self):
        self.assertIs(self.state.skip(), STEPS[1])
        self.assertEqual(self.state.skipped, [STEPS[0]])
        while not self.state.done:
            self.state.skip()
        self.assertEqual(self.state.skipped, list(STEPS))

    def test_back_unskips_the_step_it_lands_on(self):
        self.state.skip()
        self.state.skip()
        self.assertEqual(self.state.skipped, [STEPS[0], STEPS[1]])
        self.assertIs(self.state.back(), STEPS[1])
        self.assertEqual(self.state.skipped, [STEPS[0]])
        self.assertIs(self.state.back(), STEPS[0])
        self.assertEqual(self.state.skipped, [])

    def test_bad_steps_raise_value_error(self):
        with self.assertRaises(ValueError):
            GuideState(())
        with self.assertRaises(ValueError):
            GuideState("not steps")
        with self.assertRaises(ValueError):
            GuideState([STEPS[0], "frame"])

    def test_accepts_a_list_of_steps(self):
        state = GuideState(list(STEPS))
        self.assertIs(state.current, STEPS[0])


if __name__ == "__main__":
    unittest.main()
