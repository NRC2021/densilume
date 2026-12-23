"""Recipe edit helpers — ``studio/recipe_edit.py`` (issue #75, PAR-05).

Pure, headless tests for op selection (:func:`pick_ops`), merge
(:func:`merge_ops`, plan decision E4), the undo/redo history
(:class:`RecipeHistory`, decision E6) and the app-wide clipboard
(:class:`RecipeClipboard`, decision E5). No scanner, no GTK, no real
converter tool — recipes are built from real issue #71 ops.

Issue: https://github.com/NRC2021/densilume/issues/75

Run from the repo root:

    python3 -m unittest tests.test_recipe_edit -v
"""

import copy
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from studio.recipe import Recipe  # noqa: E402
from studio.recipe_edit import (  # noqa: E402
    CLIPBOARD,
    HISTORY_LIMIT,
    RecipeClipboard,
    RecipeHistory,
    merge_ops,
    merge_transferable_ops,
    pick_ops,
)

LEVELS = {"op": "levels", "v": 1, "black": 10, "mid": 1.0, "white": 240}
LEVELS_B = {"op": "levels", "v": 1, "black": 20, "mid": 1.2, "white": 200}
GRAIN = {"op": "grain", "v": 1, "strength": 2}
SHARPEN = {"op": "sharpen", "v": 1, "amount": 1.5}
HEAL = {"op": "defect_repair", "v": 1, "sensitivity": 50.0}
NEUTRAL = {"op": "neutral", "v": 1, "gains": [1.05, 1.0, 0.95]}
#: White balances picked from neutral points in ONE image each (issue
#: #80): their ``points`` mark spots in that image only.
NEUTRAL_OWN_POINTS = {
    "op": "neutral",
    "v": 1,
    "gains": [1.1, 1.0, 0.9],
    "points": [{"x": 0.25, "y": 0.75, "rgb": [120.0, 128.0, 140.0]}],
}
NEUTRAL_OTHER_POINTS = {
    "op": "neutral",
    "v": 1,
    "gains": [0.9, 1.0, 1.2],
    "points": [{"x": 0.6, "y": 0.4, "rgb": [140.0, 128.0, 110.0]}],
}
#: Strokes are file-specific (decision D4, issue #96) and never travel.
RETOUCH_OP = {
    "op": "retouch",
    "v": 1,
    "strokes": [
        {"mode": "heal", "points": [[0.5, 0.5]], "radius": 0.05, "hardness": 1.0}
    ],
}
#: Another image's strokes: must never land on a target (issue #165).
RETOUCH_OTHER = {
    "op": "retouch",
    "v": 1,
    "strokes": [
        {"mode": "heal", "points": [[0.1, 0.2]], "radius": 0.02, "hardness": 0.5}
    ],
}

SOURCE = {
    "path": "/tmp/opencode/recipe-edit.tiff",
    "sha256": "0" * 64,
    "size": [64, 48],
    "kind": "unknown",
}
OTHER_SOURCE = {
    "path": "/tmp/opencode/other.tiff",
    "sha256": "1" * 64,
    "size": [32, 32],
    "kind": "positive",
}


def recipe(*ops, source=None, output=None, app=None):
    """Build a Recipe from op dicts (output=None keeps the default block)."""
    kwargs = {"ops": list(ops), "source": source, "app": app}
    if output is not None:
        kwargs["output"] = output
    return Recipe(**kwargs)


class PickOpsTests(unittest.TestCase):
    """pick_ops: selection, canonical order, deep copies, ValueError."""

    def test_default_returns_every_op(self):
        """op_ids=None selects all of the recipe's ops, in order."""
        base = recipe(HEAL, NEUTRAL, LEVELS)
        self.assertEqual(pick_ops(base), [HEAL, NEUTRAL, LEVELS])

    def test_subset(self):
        """A subset keeps only the requested ids."""
        base = recipe(HEAL, NEUTRAL, LEVELS)
        self.assertEqual(pick_ops(base, ["levels"]), [LEVELS])
        self.assertEqual(pick_ops(base, ["neutral"]), [NEUTRAL])

    def test_canonical_order_kept(self):
        """Selection follows the recipe's (canonical) order, not the request."""
        base = recipe(HEAL, NEUTRAL, LEVELS, GRAIN, SHARPEN)
        picked = pick_ops(base, ["sharpen", "levels", "grain"])
        self.assertEqual([op["op"] for op in picked], ["levels", "grain", "sharpen"])

    def test_ids_the_recipe_lacks_are_skipped(self):
        """An id in CANONICAL_ORDER but absent from the recipe is skipped."""
        base = recipe(LEVELS)
        self.assertEqual(pick_ops(base, ["levels", "curves"]), [LEVELS])
        self.assertEqual(pick_ops(base, ["curves"]), [])

    def test_unknown_id_raises(self):
        """An id outside CANONICAL_ORDER raises ValueError."""
        base = recipe(LEVELS)
        with self.assertRaises(ValueError):
            pick_ops(base, ["banana"])
        with self.assertRaises(ValueError):
            pick_ops(base, [7])

    def test_result_is_a_deep_copy(self):
        """Mutating the result leaves the recipe unchanged."""
        base = recipe(LEVELS)
        picked = pick_ops(base)
        picked[0]["black"] = 99
        picked.append({"op": "grain", "v": 1, "strength": 1})
        self.assertEqual(base.ops, [LEVELS])

    def test_non_transferable_ops_are_left_out(self):
        """Decision D4 (issue #96): strokes never travel between images."""
        base = recipe(HEAL, RETOUCH_OP, NEUTRAL, LEVELS)
        self.assertEqual(pick_ops(base), [HEAL, NEUTRAL, LEVELS])
        self.assertEqual(pick_ops(base, ["retouch"]), [])
        self.assertEqual(pick_ops(base, ["retouch", "levels"]), [LEVELS])

    def test_non_recipe_raises(self):
        """A non-Recipe raises ValueError."""
        with self.assertRaises(ValueError):
            pick_ops({"ops": []})
        with self.assertRaises(ValueError):
            pick_ops({"ops": []}, ["levels"])


class MergeOpsTests(unittest.TestCase):
    """merge_ops: replace, add, sort, replace_all, no mutation (E4)."""

    def test_replaces_same_id_op(self):
        """An incoming op replaces the target op with the same id."""
        base = recipe(LEVELS, GRAIN)
        merged = merge_ops(base, [LEVELS_B])
        self.assertEqual(merged.ops, [LEVELS_B, GRAIN])

    def test_adds_new_op_in_canonical_order(self):
        """A new op is added and the result follows CANONICAL_ORDER."""
        base = recipe(GRAIN)  # grain sits after levels
        merged = merge_ops(base, [LEVELS])
        self.assertEqual([op["op"] for op in merged.ops], ["levels", "grain"])

    def test_keeps_target_only_ops(self):
        """Ops the target has and the paste does not are kept."""
        base = recipe(HEAL, NEUTRAL, LEVELS)
        merged = merge_ops(base, [GRAIN])
        self.assertEqual([op["op"] for op in merged.ops], ["defect_repair", "neutral", "levels", "grain"])

    def test_replace_all_gives_exactly_the_incoming_ops(self):
        """replace_all=True makes the ops list exactly `ops`."""
        base = recipe(HEAL, NEUTRAL, LEVELS)
        merged = merge_ops(base, [SHARPEN], replace_all=True)
        self.assertEqual(merged.ops, [SHARPEN])

    def test_replace_all_accepts_empty(self):
        """replace_all with no ops empties the ops list."""
        base = recipe(LEVELS)
        merged = merge_ops(base, [], replace_all=True)
        self.assertEqual(merged.ops, [])

    def test_source_and_output_come_from_the_target(self):
        """The target's source, output and app are carried over."""
        base = recipe(
            LEVELS,
            source=dict(SOURCE),
            output={"depth": "8", "icc": "srgb", "size": [10, 10]},
            app="tester",
        )
        incoming = recipe(GRAIN, source=dict(OTHER_SOURCE))
        merged = merge_ops(base, incoming.ops)
        self.assertEqual(merged.source, SOURCE)
        self.assertEqual(merged.output, {"depth": "8", "icc": "srgb", "size": [10, 10]})
        self.assertEqual(merged.app, "tester")

    def test_inputs_are_not_mutated(self):
        """Neither the recipe nor the incoming ops list changes."""
        base = recipe(LEVELS, GRAIN)
        incoming = [copy.deepcopy(LEVELS_B)]
        before_base = base.to_dict()
        before_incoming = copy.deepcopy(incoming)
        merged = merge_ops(base, incoming)
        merged.ops[0]["black"] = 99
        self.assertEqual(base.to_dict(), before_base)
        self.assertEqual(incoming, before_incoming)

    def test_result_is_a_new_recipe(self):
        """The result never is the input object."""
        base = recipe(LEVELS)
        self.assertIsNot(merge_ops(base, [GRAIN]), base)

    def test_bad_ops_raise(self):
        """Bad ops raise ValueError (unknown op, out of order)."""
        base = recipe(LEVELS)
        with self.assertRaises(ValueError):
            merge_ops(base, [{"op": "banana", "v": 1}])
        with self.assertRaises(ValueError):
            merge_ops(base, [GRAIN, LEVELS])  # out of canonical order
        with self.assertRaises(ValueError):
            merge_ops(base, "not-a-list")

    def test_non_recipe_raises(self):
        """A non-Recipe target raises ValueError."""
        with self.assertRaises(ValueError):
            merge_ops({}, [LEVELS])


class RecipeHistoryTests(unittest.TestCase):
    """RecipeHistory: exact state restore, redo clearing, limits (E6)."""

    def test_history_limit_constant(self):
        """HISTORY_LIMIT is the documented 100."""
        self.assertEqual(HISTORY_LIMIT, 100)

    def test_undo_redo_restore_states_exactly(self):
        """push A, B, C: undo, undo, redo, redo return the exact dicts."""
        a = recipe(LEVELS)
        b = recipe(LEVELS_B)
        c = recipe(LEVELS_B, GRAIN)
        history = RecipeHistory(a)
        self.assertTrue(history.push(b))
        self.assertTrue(history.push(c))
        self.assertEqual(history.current.to_dict(), c.to_dict())
        self.assertEqual(history.undo().to_dict(), b.to_dict())
        self.assertEqual(history.undo().to_dict(), a.to_dict())
        self.assertIsNone(history.undo())
        self.assertEqual(history.redo().to_dict(), b.to_dict())
        self.assertEqual(history.redo().to_dict(), c.to_dict())
        self.assertIsNone(history.redo())

    def test_push_equal_recipe_returns_false(self):
        """A push of the current state changes nothing."""
        a = recipe(LEVELS)
        history = RecipeHistory(a)
        self.assertFalse(history.push(recipe(LEVELS)))
        self.assertFalse(history.can_undo)
        self.assertFalse(history.can_redo)

    def test_equal_push_does_not_clear_redo(self):
        """An equal push after an undo is "no change": redo survives."""
        history = RecipeHistory(recipe(LEVELS))
        history.push(recipe(LEVELS_B))
        history.undo()
        self.assertTrue(history.can_redo)
        self.assertFalse(history.push(recipe(LEVELS)))
        self.assertTrue(history.can_redo)

    def test_push_after_undo_clears_redo(self):
        """A different push after an undo drops the redo tail."""
        history = RecipeHistory(recipe(LEVELS))
        history.push(recipe(LEVELS_B))
        history.undo()
        self.assertTrue(history.can_redo)
        self.assertTrue(history.push(recipe(GRAIN)))
        self.assertFalse(history.can_redo)
        self.assertEqual(history.current.to_dict(), recipe(GRAIN).to_dict())

    def test_limit_keeps_only_the_newest_undo_states(self):
        """limit=3 keeps 3 undo states; older ones are dropped."""
        history = RecipeHistory(recipe(LEVELS), limit=3)
        recipes = [recipe(GRAIN), recipe(SHARPEN), recipe(HEAL), recipe(NEUTRAL)]
        for item in recipes:
            self.assertTrue(history.push(item))
        self.assertEqual(
            history.undo().to_dict(), recipes[2].to_dict()
        )  # HEAL
        self.assertEqual(history.undo().to_dict(), recipes[1].to_dict())  # SHARPEN
        self.assertEqual(history.undo().to_dict(), recipes[0].to_dict())  # GRAIN
        self.assertIsNone(history.undo())  # the initial state was dropped

    def test_reset_empties_both_stacks(self):
        """reset starts over: nothing to undo and nothing to redo."""
        history = RecipeHistory(recipe(LEVELS))
        history.push(recipe(LEVELS_B))
        history.push(recipe(GRAIN))
        history.undo()
        history.reset(recipe(SHARPEN))
        self.assertFalse(history.can_undo)
        self.assertFalse(history.can_redo)
        self.assertEqual(history.current.to_dict(), recipe(SHARPEN).to_dict())

    def test_current_is_a_fresh_recipe(self):
        """Mutating current never reaches the stored snapshot."""
        history = RecipeHistory(recipe(LEVELS))
        first = history.current
        first.ops[0]["black"] = 99
        self.assertEqual(history.current.to_dict(), recipe(LEVELS).to_dict())

    def test_bad_constructor_arguments(self):
        """A non-Recipe initial or a limit < 1 raises ValueError."""
        with self.assertRaises(ValueError):
            RecipeHistory({"ops": []})
        with self.assertRaises(ValueError):
            RecipeHistory(recipe(LEVELS), limit=0)
        with self.assertRaises(ValueError):
            RecipeHistory(recipe(LEVELS), limit=True)
        with self.assertRaises(ValueError):
            RecipeHistory(recipe(LEVELS), limit="3")

    def test_push_and_reset_reject_non_recipes(self):
        """push/reset of a non-Recipe raises ValueError."""
        history = RecipeHistory(recipe(LEVELS))
        with self.assertRaises(ValueError):
            history.push({"ops": []})
        with self.assertRaises(ValueError):
            history.reset({"ops": []})


class MergeTransferableOpsTests(unittest.TestCase):
    """merge_transferable_ops: strokes stay with their own image.

    Issue #165 (decision D4): a settings file or preset applied to
    another image never brings its strokes along, and the target keeps
    its own, for whole (``replace_all``) and partial applies alike.

    Run: ``python3 -m unittest tests.test_recipe_edit.MergeTransferableOpsTests -v``
    """

    def test_whole_apply_drops_incoming_and_keeps_the_targets_strokes(self):
        """The issue's case: settings replace, strokes stay the target's."""
        merged = merge_transferable_ops(
            recipe(RETOUCH_OP, GRAIN), [RETOUCH_OTHER, LEVELS], replace_all=True
        )
        self.assertEqual(merged.ops, [RETOUCH_OP, LEVELS])

    def test_partial_apply_drops_incoming_and_keeps_the_targets_strokes(self):
        """A partial apply adds/replaces settings, never strokes."""
        merged = merge_transferable_ops(
            recipe(RETOUCH_OP, GRAIN), [RETOUCH_OTHER, LEVELS]
        )
        self.assertEqual(merged.ops, [RETOUCH_OP, LEVELS, GRAIN])

    def test_a_target_without_strokes_gains_none(self):
        """Neither kind of apply gives a stroke-free target strokes."""
        for replace_all in (False, True):
            with self.subTest(replace_all=replace_all):
                merged = merge_transferable_ops(
                    recipe(GRAIN), [RETOUCH_OTHER, LEVELS], replace_all=replace_all
                )
                self.assertNotIn("retouch", [op["op"] for op in merged.ops])

    def test_strokes_only_incoming_changes_nothing_on_a_partial_apply(self):
        """Only strokes incoming: a partial apply leaves the target as it was."""
        target = recipe(RETOUCH_OP, GRAIN)
        merged = merge_transferable_ops(target, [RETOUCH_OTHER])
        self.assertEqual(merged.ops, target.ops)

    def test_keeps_source_output_and_app(self):
        """Like merge_ops: the target's source/output/app blocks are kept."""
        target = recipe(RETOUCH_OP, source=SOURCE)
        merged = merge_transferable_ops(target, [LEVELS], replace_all=True)
        self.assertEqual(merged.source, target.source)
        self.assertEqual(merged.output, target.output)
        self.assertEqual(merged.app, target.app)

    def test_inputs_are_never_mutated(self):
        """The target recipe and the incoming list are left untouched."""
        target = recipe(RETOUCH_OP, GRAIN)
        target_before = copy.deepcopy(target.to_dict())
        incoming = [RETOUCH_OTHER, LEVELS]
        incoming_before = copy.deepcopy(incoming)
        merged = merge_transferable_ops(target, incoming, replace_all=True)
        self.assertEqual(target.to_dict(), target_before)
        self.assertEqual(incoming, incoming_before)
        merged.ops[0]["strokes"].clear()
        self.assertEqual(target.to_dict(), target_before)

    def test_incoming_white_balance_arrives_without_its_markers(self):
        """Issue #80: another image's neutral points never land here.

        The incoming gains replace the target's white balance, markers
        included (River's decision, 2026-12-08): they would no longer
        explain the new gains. Whole and partial applies alike.
        """
        for replace_all in (False, True):
            with self.subTest(replace_all=replace_all):
                merged = merge_transferable_ops(
                    recipe(NEUTRAL_OWN_POINTS, GRAIN),
                    [NEUTRAL_OTHER_POINTS, LEVELS],
                    replace_all=replace_all,
                )
                neutral = [op for op in merged.ops if op["op"] == "neutral"]
                self.assertEqual(
                    neutral, [{"op": "neutral", "v": 1, "gains": [0.9, 1.0, 1.2]}]
                )
        self.assertIn("points", NEUTRAL_OTHER_POINTS)  # the input is untouched

    def test_the_targets_markers_stay_when_no_white_balance_arrives(self):
        """A partial apply without a neutral op leaves the target's markers."""
        merged = merge_transferable_ops(recipe(NEUTRAL_OWN_POINTS, GRAIN), [LEVELS])
        self.assertIn(NEUTRAL_OWN_POINTS, merged.ops)

    def test_bad_input_raises_value_error(self):
        """A bad op or a non-Recipe target raises ValueError, as merge_ops."""
        with self.assertRaises(ValueError):
            merge_transferable_ops(recipe(LEVELS), [{"op": "banana", "v": 1}])
        with self.assertRaises(ValueError):
            merge_transferable_ops({"ops": []}, [LEVELS])


class RecipeClipboardTests(unittest.TestCase):
    """RecipeClipboard: whole vs partial paste, empty paste (E5)."""

    def setUp(self):
        self.clipboard = RecipeClipboard()

    def test_empty_paste_raises(self):
        """Nothing copied yet: paste_onto raises ValueError."""
        with self.assertRaises(ValueError):
            self.clipboard.paste_onto(recipe(LEVELS))
        self.assertFalse(self.clipboard.has_content)

    def test_whole_copy_paste_replaces_the_ops(self):
        """A whole copy replaces the target's whole ops list."""
        self.assertEqual(self.clipboard.copy(recipe(HEAL, NEUTRAL)), 2)
        self.assertTrue(self.clipboard.has_content)
        pasted = self.clipboard.paste_onto(recipe(LEVELS, GRAIN))
        self.assertEqual(pasted.ops, [HEAL, NEUTRAL])

    def test_partial_copy_paste_merges(self):
        """A partial copy adds or replaces, and keeps target-only ops."""
        self.assertEqual(self.clipboard.copy(recipe(LEVELS_B, SHARPEN), ["levels"]), 1)
        pasted = self.clipboard.paste_onto(recipe(LEVELS, GRAIN))
        self.assertEqual([op["op"] for op in pasted.ops], ["levels", "grain"])
        self.assertEqual(pasted.ops[0], LEVELS_B)

    def test_partial_copy_paste_can_add_an_op(self):
        """A partial paste of a new op adds it in canonical order."""
        self.clipboard.copy(recipe(GRAIN, SHARPEN), ["sharpen"])
        pasted = self.clipboard.paste_onto(recipe(LEVELS))
        self.assertEqual([op["op"] for op in pasted.ops], ["levels", "sharpen"])

    def test_copy_zero_ops_when_whole_sets_content(self):
        """A whole copy of an empty recipe still holds pasteable content."""
        self.assertEqual(self.clipboard.copy(recipe()), 0)
        self.assertTrue(self.clipboard.has_content)
        self.assertEqual(self.clipboard.paste_onto(recipe(LEVELS)).ops, [])

    def test_op_ids_and_clear(self):
        """op_ids lists the held ids; clear drops them."""
        self.clipboard.copy(recipe(HEAL, LEVELS))
        self.assertEqual(self.clipboard.op_ids(), ["defect_repair", "levels"])
        self.clipboard.clear()
        self.assertFalse(self.clipboard.has_content)
        self.assertEqual(self.clipboard.op_ids(), [])
        with self.assertRaises(ValueError):
            self.clipboard.paste_onto(recipe(LEVELS))

    def test_strokes_never_travel(self):
        """Decision D4 (issue #96): a copy holds no ``retouch`` op."""
        self.assertEqual(self.clipboard.copy(recipe(HEAL, RETOUCH_OP)), 1)
        self.assertEqual(self.clipboard.op_ids(), ["defect_repair"])
        pasted = self.clipboard.paste_onto(recipe())
        self.assertEqual(pasted.ops, [HEAL])

    def test_whole_paste_keeps_the_targets_own_strokes(self):
        """A paste replaces the settings, never the target's strokes."""
        self.clipboard.copy(recipe(HEAL, RETOUCH_OP, NEUTRAL))
        pasted = self.clipboard.paste_onto(recipe(RETOUCH_OP, LEVELS))
        self.assertEqual(
            [op["op"] for op in pasted.ops], ["defect_repair", "retouch", "neutral"]
        )
        self.assertEqual(pasted.ops[1], RETOUCH_OP)

    def test_clipboard_holds_copies(self):
        """Editing the source recipe after a copy never edits the held ops."""
        base = recipe(LEVELS)
        self.clipboard.copy(base)
        base.ops[0]["black"] = 99
        pasted = self.clipboard.paste_onto(recipe())
        self.assertEqual(pasted.ops, [LEVELS])

    def test_module_clipboard_is_shared(self):
        """CLIPBOARD is one app-wide instance."""
        self.assertIsInstance(CLIPBOARD, RecipeClipboard)
        CLIPBOARD.clear()


if __name__ == "__main__":
    unittest.main()
