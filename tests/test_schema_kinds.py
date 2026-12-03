"""Issue #71 (PAR-01): the shared op-parameter schema kinds.

Headless and scanner-free. Covers the kinds declared by
``studio.ops._schema``: ``int``, ``number``, ``number3``, ``choice``,
and the two added for the tone/colour/negative round (PAR-10..36):

- ``bool``: exactly ``True``/``False`` -- bool is a subclass of int,
  so the check must reject ``0``/``1``;
- ``points``: a list of ``lo..hi`` entries (the bounds count entries,
  not numbers), each entry a list/tuple of finite numbers, normalised
  to a list of lists of floats. Per-entry length and value ranges are
  the op's own ``validate`` business, not the schema's.

Run from the repo root:

    python3 -m unittest tests.test_schema_kinds -v
"""

import math
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from studio.ops._schema import Param, check_params


def schema(*params):
    return params


class IntNumberTests(unittest.TestCase):
    def test_int_normalises_and_clamps(self):
        s = schema(Param("n", "int", 0, 10, 3))
        self.assertEqual(check_params("op", {}, s), {"n": 3})
        self.assertEqual(check_params("op", {"n": 7.0}, s), {"n": 7})
        self.assertIsInstance(check_params("op", {"n": 7.0}, s)["n"], int)

    def test_int_rejects_bools_and_fractions(self):
        s = schema(Param("n", "int", 0, 10, 3))
        for bad in (True, False, 2.5, "3", None, math.nan):
            with self.subTest(value=bad), self.assertRaises(ValueError):
                check_params("op", {"n": bad}, s)

    def test_number_normalises_to_float(self):
        s = schema(Param("x", "number", -1.0, 1.0, 0.0))
        self.assertEqual(check_params("op", {"x": 1}, s), {"x": 1.0})
        self.assertIsInstance(check_params("op", {"x": 1}, s)["x"], float)

    def test_number_rejects_out_of_range_and_non_finite(self):
        s = schema(Param("x", "number", -1.0, 1.0, 0.0))
        for bad in (-1.5, 1.5, True, "0.5", None, math.inf, -math.inf):
            with self.subTest(value=bad), self.assertRaises(ValueError):
                check_params("op", {"x": bad}, s)

    def test_number3_requires_exactly_three(self):
        s = schema(Param("v", "number3", 0.0, 1.0, [0.5, 0.5, 0.5]))
        self.assertEqual(
            check_params("op", {"v": (1, 0, 0.5)}, s), {"v": [1.0, 0.0, 0.5]}
        )
        for bad in ([1.0, 1.0], [1.0, 1.0, 1.0, 1.0], "abc", None, 5, [True, 1.0, 1.0]):
            with self.subTest(value=bad), self.assertRaises(ValueError):
                check_params("op", {"v": bad}, s)


class ChoiceTests(unittest.TestCase):
    def test_choice_accepts_only_declared_values(self):
        s = schema(Param("c", "choice", None, None, "a", lambda: ("a", "b")))
        self.assertEqual(check_params("op", {"c": "b"}, s), {"c": "b"})
        self.assertEqual(check_params("op", {}, s), {"c": "a"})
        for bad in ("c", "", 5, None, True):
            with self.subTest(value=bad), self.assertRaises(ValueError):
                check_params("op", {"c": bad}, s)


class BoolTests(unittest.TestCase):
    """The bool kind must reject ints even though bool subclasses int."""

    def schema(self):
        return schema(Param("flag", "bool", None, None, False))

    def test_accepts_true_and_false(self):
        s = self.schema()
        self.assertIs(check_params("op", {"flag": True}, s)["flag"], True)
        self.assertIs(check_params("op", {"flag": False}, s)["flag"], False)

    def test_default_is_used_when_missing(self):
        self.assertIs(check_params("op", {}, self.schema())["flag"], False)

    def test_rejects_ints_strings_and_none(self):
        s = self.schema()
        for bad in (0, 1, 2, -1, "true", "", None, 1.5, [], {}):
            with self.subTest(value=bad), self.assertRaises(ValueError):
                check_params("op", {"flag": bad}, s)

    def test_unknown_key_is_still_rejected(self):
        with self.assertRaises(ValueError):
            check_params("op", {"flag": True, "extra": 1}, self.schema())


class PointsTests(unittest.TestCase):
    def schema(self, lo=None, hi=None):
        return schema(Param("pts", "points", lo, hi, []))

    def test_normalises_to_lists_of_floats(self):
        got = check_params("op", {"pts": [[1, 2], (3.5, 4)]}, self.schema())["pts"]
        self.assertEqual(got, [[1.0, 2.0], [3.5, 4.0]])
        self.assertIsInstance(got, list)
        for entry in got:
            self.assertIsInstance(entry, list)
            for value in entry:
                self.assertIsInstance(value, float)

    def test_default_is_an_empty_list(self):
        self.assertEqual(check_params("op", {}, self.schema())["pts"], [])

    def test_entry_count_bounds_are_enforced(self):
        s = self.schema(lo=1, hi=3)
        check_params("op", {"pts": [[0, 0]]}, s)
        check_params("op", {"pts": [[0, 0], [1, 1], [2, 2]]}, s)
        with self.assertRaises(ValueError):
            check_params("op", {"pts": []}, s)
        with self.assertRaises(ValueError):
            check_params("op", {"pts": [[0, 0]] * 4}, s)

    def test_no_upper_bound_accepts_any_count_at_or_above_lo(self):
        s = self.schema(lo=2)
        check_params("op", {"pts": [[0, 0], [1, 1]]}, s)
        check_params("op", {"pts": [[0, 0]] * 50}, s)
        with self.assertRaises(ValueError):
            check_params("op", {"pts": [[0, 0]]}, s)

    def test_rejects_non_list_values(self):
        s = self.schema()
        for bad in ("pts", 5, None, True, {"x": 1}):
            with self.subTest(value=bad), self.assertRaises(ValueError):
                check_params("op", {"pts": bad}, s)

    def test_rejects_entries_that_are_not_lists(self):
        s = self.schema()
        for bad in ([[1, 2], "x"], [5], [None], [True], [{"a": 1}]):
            with self.subTest(value=bad), self.assertRaises(ValueError):
                check_params("op", {"pts": bad}, s)

    def test_rejects_non_numeric_and_non_finite_entry_items(self):
        s = self.schema()
        for bad in (
            [[1, "x"]],
            [[None, 1.0]],
            [[True, 1.0]],
            [[math.nan, 1.0]],
            [[1.0, math.inf]],
        ):
            with self.subTest(value=bad), self.assertRaises(ValueError):
                check_params("op", {"pts": bad}, s)

    def test_per_entry_length_is_not_the_schemas_business(self):
        """Mixed point widths pass here; ops reject what they cannot use."""
        s = self.schema()
        got = check_params("op", {"pts": [[1.0], [2.0, 3.0, 4.0]]}, s)["pts"]
        self.assertEqual(got, [[1.0], [2.0, 3.0, 4.0]])


class ContractTests(unittest.TestCase):
    def test_unknown_kind_is_rejected(self):
        s = schema(Param("m", "mystery", 0, 1, 0))
        with self.assertRaises(ValueError):
            check_params("op", {"m": 1}, s)

    def test_unknown_keys_raise_naming_the_parameter(self):
        s = schema(Param("n", "int", 0, 10, 3))
        with self.assertRaises(ValueError) as caught:
            check_params("op", {"bogus": 1}, s)
        self.assertIn("bogus", str(caught.exception))

    def test_missing_keys_take_defaults_and_input_is_not_mutated(self):
        s = schema(Param("n", "int", 0, 10, 3), Param("flag", "bool", None, None, True))
        params = {"n": 5}
        got = check_params("op", params, s)
        self.assertEqual(params, {"n": 5})
        self.assertEqual(got, {"n": 5, "flag": True})

    def test_errors_name_the_parameter(self):
        s = schema(Param("flag", "bool", None, None, False))
        with self.assertRaises(ValueError) as caught:
            check_params("op", {"flag": 1}, s)
        self.assertIn("op.flag", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
