"""Saved frame layouts — ``studio/layouts.py`` (issue #102 / PAR-52).

Pure, headless tests for the layout file format and API: save/load
round trip, listing, rename, delete, the full ``ValueError`` contract
matrix, name sanitising (traversal can never survive), ``clamp_frames``
and the atomic-write / originals-never-modified guarantees — plus the
built-in starter layouts (measured fixture values pinned, honest-label
hard-rule scan, TPU-bounds acceptance). No scanner, no GTK — except
the ONE clamp-agreement check against
``preview_canvas.mm_to_scan_area_v2``, which runs under the house
GTK skip because that module imports GTK.

Issue: https://github.com/NRC2021/densilume/issues/102

Run from the repo root:

    python3 -m unittest tests.test_layouts -v
"""

import json
import os
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from studio import layouts  # noqa: E402

_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None


def make_scratch_dir() -> Path:
    """A private throwaway directory for one test."""
    return Path(
        tempfile.mkdtemp(prefix="pn-layout-tests-", dir=_SCRATCH_BASE)
    ).resolve()


def _gtk_available() -> bool:
    try:
        import gi

        gi.require_version("Gtk", "4.0")
        gi.require_version("Adw", "1")
        gi.require_version("Gdk", "4.0")
        gi.require_version("Graphene", "1.0")
        return True
    except Exception:
        return False


GTK_AVAILABLE = _gtk_available()


class LayoutFileTests(unittest.TestCase):
    """Save/load round trip and the on-disk format (headless)."""

    def setUp(self):
        self.tmp = make_scratch_dir()
        self.layouts_dir = self.tmp / "layouts"

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_save_load_round_trip_preserves_everything(self):
        path = layouts.save_layout(
            self.layouts_dir,
            "Lomo 35 sprockets",
            "Transparency Unit",
            [(1.0, 2.0, 36.0, 24.0), (10.5, 30.25, 38.5, 25.5)],
            notes="35 mm strip, sprockets up",
        )
        self.assertEqual(path.name, "Lomo-35-sprockets.json")
        loaded = layouts.load_layout(self.layouts_dir, "Lomo 35 sprockets")
        self.assertEqual(loaded["name"], "Lomo 35 sprockets")
        self.assertEqual(loaded["source"], "Transparency Unit")
        self.assertEqual(loaded["notes"], "35 mm strip, sprockets up")
        self.assertEqual(
            loaded["frames"],
            [(1.0, 2.0, 36.0, 24.0), (10.5, 30.25, 38.5, 25.5)],
        )

    def test_payload_format_is_schema_v1_json(self):
        path = layouts.save_layout(
            self.layouts_dir,
            "Holder A",
            "Flatbed",
            [(0.0, 0.0, 36.0, 24.0)],
        )
        payload = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(payload["schema"], 1)
        self.assertEqual(payload["name"], "Holder A")
        self.assertEqual(payload["source"], "Flatbed")
        self.assertEqual(payload["notes"], "")
        self.assertEqual(payload["frames"], [[0.0, 0.0, 36.0, 24.0]])
        # Written atomically: no stray temp files remain.
        self.assertEqual(sorted(p.name for p in self.layouts_dir.iterdir()),
                         ["Holder-A.json"])

    def test_save_creates_the_directory_when_missing(self):
        self.assertFalse(self.layouts_dir.exists())
        path = layouts.save_layout(
            self.layouts_dir, "First", "Flatbed", [(0.0, 0.0, 10.0, 10.0)]
        )
        self.assertTrue(path.is_file())

    def test_load_accepts_the_display_name_it_was_saved_under(self):
        layouts.save_layout(
            self.layouts_dir, "My Holder", "Flatbed", [(0.0, 0.0, 10.0, 10.0)]
        )
        loaded = layouts.load_layout(self.layouts_dir, "My Holder")
        self.assertEqual(loaded["name"], "My Holder")
        self.assertEqual(loaded["frames"], [(0.0, 0.0, 10.0, 10.0)])


class ListLayoutsTests(unittest.TestCase):
    """list_layouts: sorting, missing dir, corrupt files skipped."""

    def setUp(self):
        self.tmp = make_scratch_dir()
        self.layouts_dir = self.tmp / "layouts"

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_missing_directory_lists_nothing(self):
        self.assertEqual(layouts.list_layouts(self.tmp / "nope"), [])

    def test_sorted_case_insensitively(self):
        for name, box in (
            ("beta", (0.0, 0.0, 10.0, 10.0)),
            ("Alpha", (0.0, 0.0, 10.0, 10.0)),
            ("gamma", (0.0, 0.0, 10.0, 10.0)),
        ):
            layouts.save_layout(self.layouts_dir, name, "Flatbed", [box])
        self.assertEqual(
            layouts.list_layouts(self.layouts_dir), ["Alpha", "beta", "gamma"]
        )

    def test_corrupt_file_is_skipped_but_the_rest_stay_loadable(self):
        layouts.save_layout(
            self.layouts_dir, "Good", "Flatbed", [(0.0, 0.0, 10.0, 10.0)]
        )
        (self.layouts_dir / "zzz-corrupt.json").write_text(
            "{ not json", encoding="utf-8"
        )
        self.assertEqual(layouts.list_layouts(self.layouts_dir), ["Good"])
        # The loadable set is intact and the corrupt one surfaces only
        # when loaded explicitly.
        self.assertEqual(
            layouts.load_layout(self.layouts_dir, "Good")["name"], "Good"
        )
        with self.assertRaises(ValueError):
            layouts.load_layout(self.layouts_dir, "zzz-corrupt")


class RenameDeleteTests(unittest.TestCase):
    """rename_layout / delete_layout semantics (headless)."""

    def setUp(self):
        self.tmp = make_scratch_dir()
        self.layouts_dir = self.tmp / "layouts"

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _save(self, name, notes=""):
        return layouts.save_layout(
            self.layouts_dir,
            name,
            "Flatbed",
            [(1.0, 2.0, 36.0, 24.0)],
            notes=notes,
        )

    def test_rename_moves_and_rewrites_the_name(self):
        old_path = self._save("Old Name", notes="keep me")
        new_path = layouts.rename_layout(self.layouts_dir, "Old Name", "New Name")
        self.assertEqual(new_path.name, "New-Name.json")
        self.assertFalse(old_path.exists())
        self.assertTrue(new_path.is_file())
        loaded = layouts.load_layout(self.layouts_dir, "New Name")
        self.assertEqual(loaded["name"], "New Name")
        self.assertEqual(loaded["source"], "Flatbed")
        self.assertEqual(loaded["notes"], "keep me")
        self.assertEqual(loaded["frames"], [(1.0, 2.0, 36.0, 24.0)])

    def test_rename_missing_source_raises(self):
        with self.assertRaises(ValueError):
            layouts.rename_layout(self.layouts_dir, "Ghost", "Whatever")

    def test_rename_onto_existing_target_raises(self):
        self._save("One")
        self._save("Two")
        with self.assertRaises(ValueError):
            layouts.rename_layout(self.layouts_dir, "One", "Two")
        # Neither file was disturbed.
        self.assertEqual(
            layouts.list_layouts(self.layouts_dir), ["One", "Two"]
        )

    def test_delete_true_then_false(self):
        self._save("Doomed")
        self.assertTrue(layouts.delete_layout(self.layouts_dir, "Doomed"))
        self.assertFalse(layouts.delete_layout(self.layouts_dir, "Doomed"))

    def test_delete_on_missing_directory_is_false(self):
        self.assertFalse(layouts.delete_layout(self.tmp / "nope", "Ghost"))


class ValueErrorContractTests(unittest.TestCase):
    """Every bad parameter raises ValueError — nothing else (issue #102)."""

    def setUp(self):
        self.tmp = make_scratch_dir()
        self.layouts_dir = self.tmp / "layouts"

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _save(self, name="Name", source="Flatbed", frames=None, notes=""):
        if frames is None:
            frames = [(0.0, 0.0, 10.0, 10.0)]
        return layouts.save_layout(
            self.layouts_dir, name, source, frames, notes
        )

    def test_bad_names_raise(self):
        for bad in ("", "   ", "x" * 65, None, 5):
            with self.assertRaises(ValueError):
                self._save(name=bad)

    def test_bad_source_raises(self):
        for bad in ("", "   ", None, 7):
            with self.assertRaises(ValueError):
                self._save(source=bad)

    def test_bad_notes_raise(self):
        with self.assertRaises(ValueError):
            self._save(notes="x" * 501)
        with self.assertRaises(ValueError):
            self._save(notes=5)

    def test_empty_and_oversized_frame_lists_raise(self):
        with self.assertRaises(ValueError):
            self._save(frames=[])
        with self.assertRaises(ValueError):
            self._save(frames=[(0.0, 0.0, 1.0, 1.0)] * 65)

    def test_non_list_frames_raise(self):
        with self.assertRaises(ValueError):
            self._save(frames=((0.0, 0.0, 1.0, 1.0),))
        with self.assertRaises(ValueError):
            self._save(frames={"a": 1})

    def test_wrong_arity_names_the_frame_index(self):
        with self.assertRaises(ValueError) as ctx:
            self._save(frames=[(0.0, 0.0, 1.0, 1.0), (1.0, 2.0, 3.0)])
        self.assertIn("frame 1", str(ctx.exception))

    def test_non_list_entry_names_the_frame_index(self):
        with self.assertRaises(ValueError) as ctx:
            self._save(frames=[(0.0, 0.0, 1.0, 1.0), "abcd"])
        self.assertIn("frame 1", str(ctx.exception))

    def test_non_numeric_and_non_finite_values_raise(self):
        cases = [
            [(0.0, 0.0, "wide", 1.0)],
            [(0.0, 0.0, float("inf"), 1.0)],
            [(0.0, 0.0, float("nan"), 1.0)],
            [(0.0, 0.0, float("-inf"), 1.0)],
            [(0.0, 0.0, True, 1.0)],  # bool is not a measurement
            [(None, 0.0, 1.0, 1.0)],
        ]
        for frames in cases:
            with self.assertRaises(ValueError):
                self._save(frames=frames)

    def test_non_positive_width_or_height_raise(self):
        for frames in (
            [(0.0, 0.0, 0.0, 1.0)],
            [(0.0, 0.0, -5.0, 1.0)],
            [(0.0, 0.0, 1.0, 0.0)],
            [(0.0, 0.0, 1.0, -0.5)],
        ):
            with self.assertRaises(ValueError):
                self._save(frames=frames)

    def _write_raw(self, text):
        self.layouts_dir.mkdir(parents=True, exist_ok=True)
        (self.layouts_dir / "Raw.json").write_text(text, encoding="utf-8")

    def test_bad_or_missing_schema_raise(self):
        base = {
            "name": "Raw",
            "source": "Flatbed",
            "frames": [[0.0, 0.0, 10.0, 10.0]],
        }
        for schema in (2, 0, "1", True, None):
            payload = dict(base)
            if schema is not None:
                payload["schema"] = schema
            self._write_raw(json.dumps(payload))
            with self.assertRaises(ValueError):
                layouts.load_layout(self.layouts_dir, "Raw")

    def test_unparseable_json_is_a_plain_value_error(self):
        self._write_raw("{ definitely not json")
        with self.assertRaises(ValueError) as ctx:
            layouts.load_layout(self.layouts_dir, "Raw")
        self.assertNotIsInstance(ctx.exception, json.JSONDecodeError)

    def test_missing_file_on_load_raises(self):
        with self.assertRaises(ValueError):
            layouts.load_layout(self.layouts_dir, "Nope")

    def test_invalid_payload_fields_raise_on_load(self):
        good = {
            "schema": 1,
            "name": "Raw",
            "source": "Flatbed",
            "notes": "",
            "frames": [[0.0, 0.0, 10.0, 10.0]],
        }
        mutations = [
            {"name": ""},
            {"name": "x" * 65},
            {"source": ""},
            {"notes": "x" * 501},
            {"notes": 7},
            {"frames": []},
            {"frames": [[0.0, 0.0, 0.0, 1.0]]},
            {"frames": [[0.0, 0.0, 1.0]]},
        ]
        for mutation in mutations:
            payload = dict(good)
            payload.update(mutation)
            self._write_raw(json.dumps(payload))
            with self.assertRaises(ValueError):
                layouts.load_layout(self.layouts_dir, "Raw")

    def test_non_dict_payload_raises(self):
        self._write_raw("[1, 2, 3]")
        with self.assertRaises(ValueError):
            layouts.load_layout(self.layouts_dir, "Raw")


class LayoutFilenameTests(unittest.TestCase):
    """layout_filename: traversal is neutralised or refused outright."""

    def test_traversal_and_hidden_names_are_neutralized(self):
        self.assertEqual(layouts.layout_filename("../evil"), "evil.json")
        self.assertEqual(layouts.layout_filename("/abs"), "abs.json")
        self.assertEqual(layouts.layout_filename(".hidden"), "hidden.json")
        self.assertEqual(layouts.layout_filename("a/b\\c"), "a-b-c.json")

    def test_impossible_names_raise(self):
        for bad in ("", "   ", "..", "...", "-", None, 5):
            with self.assertRaises(ValueError):
                layouts.layout_filename(bad)

    def test_spaces_become_hyphens(self):
        self.assertEqual(
            layouts.layout_filename("Lomo 35 sprockets"), "Lomo-35-sprockets.json"
        )

    def test_name_is_capped(self):
        stem = layouts.layout_filename("x" * 200)[: -len(".json")]
        self.assertLessEqual(len(stem), layouts.FILENAME_MAX)

    def test_result_is_never_a_path_component_escape(self):
        for name in ("../evil", "/abs", "..", ".hidden", "a/b", "x" * 200):
            try:
                filename = layouts.layout_filename(name)
            except ValueError:
                continue
            self.assertNotIn("/", filename)
            self.assertNotIn("\\", filename)
            self.assertNotIn(os.sep, filename)
            self.assertEqual(Path(filename).name, filename)
            self.assertFalse(filename.startswith("."))


class BuiltInLayoutTests(unittest.TestCase):
    """Built-in starter layouts (issue #102 / PAR-52).

    The fixture values were MEASURED on the owner's Epson V550 on
    2026-12-01 and are pinned here exactly so no later "improvement"
    can silently move them. The labels are honest or the tests fail.
    """

    #: Measured TPU scan area — the literals from
    #: ``studio.acquire.TPU_MAX_X_MM`` / ``TPU_MAX_Y_MM`` (68.58 x
    #: 242.316 mm). Duplicated rather than imported so this module
    #: stays pure stdlib; ``acquire`` is never imported into
    #: ``layouts`` either.
    TPU_MAX_X_MM = 68.58
    TPU_MAX_Y_MM = 242.316

    def test_nine_built_ins_with_unique_names_and_provenance(self):
        entries = layouts.built_in_layouts()
        self.assertEqual(len(entries), 9)
        names = [entry["name"] for entry in entries]
        self.assertEqual(len(set(names)), 9)
        # Pinned order: the dropdown shows them exactly like this.
        self.assertEqual(
            names,
            [
                "Epson 35mm strip — lane 1",
                "Epson 35mm strip — lane 2",
                "Epson 120 6×6 — 3 frames",
                "Epson 120 6×4.5 — 4 frames",
                "Epson 120 6×7 — 3 frames",
                "Epson 120 6×9 — 2 frames",
                "Epson 4-up mounted slides",
                "Lomo 35mm — sprockets (full-bleed)",
                "Lomo 35mm — clean frames",
            ],
        )
        for entry in entries:
            self.assertEqual(entry["source"], "Transparency Unit")
            self.assertTrue(entry["notes"].strip())
            self.assertEqual(
                sorted(entry), ["frames", "name", "notes", "source"]
            )

    def test_every_frame_lies_inside_the_tpu_bounds(self):
        """Issue AC: built-ins load inside the TPU bounds."""
        for entry in layouts.built_in_layouts():
            for frame in entry["frames"]:
                left, top, width, height = frame
                context = f"{entry['name']!r} frame {frame!r}"
                self.assertGreaterEqual(left, 0.0, context)
                self.assertGreaterEqual(top, 0.0, context)
                self.assertLessEqual(
                    left + width, self.TPU_MAX_X_MM + 1e-6, context
                )
                self.assertLessEqual(
                    top + height, self.TPU_MAX_Y_MM + 1e-6, context
                )

    def test_labels_make_no_enhancement_claims(self):
        """Hard-rule scan: no AI/ICE/infrared-class claims (ADR-0006).

        Uppercase-sensitive for the acronyms so ordinary words like
        "said" or "available" never false-positive; case-insensitive
        for the three trademarked names.
        """
        for entry in layouts.built_in_layouts():
            text = f"{entry['name']} {entry['notes']}"
            for token in ("AI", "ICE", "GANE", "AACO"):
                self.assertIsNone(
                    re.search(rf"\b{token}\b", text),
                    f"{entry['name']!r} claims {token!r}",
                )
            for token in ("infrared", "NegaFix", "SRDx"):
                self.assertIsNone(
                    re.search(rf"\b{token}\b", text, re.IGNORECASE),
                    f"{entry['name']!r} claims {token!r}",
                )

    def test_measured_fixture_frames_are_pinned(self):
        entries = layouts.built_in_layouts()
        self.assertEqual(
            [len(entry["frames"]) for entry in entries],
            [6, 6, 3, 4, 3, 2, 4, 6, 6],
        )
        # The measured entries (strip lanes, 120 6×6, slides, Lomo
        # sprockets) — first/last frames exactly as measured on the
        # V550 (2026-12-01).
        fixtures = (
            (entries[0]["frames"][0], (1.92, 15.12, 24.82, 36.0)),
            (entries[2]["frames"][2], (4.41, 141.18, 57.19, 56.0)),
            (entries[6]["frames"][0], (6.845, 17.594, 51.371, 51.258)),
            (entries[6]["frames"][3], (6.845, 182.166, 51.371, 51.321)),
            (entries[7]["frames"][5], (27.9, 199.5, 33.6, 36.0)),
        )
        for frame, want in fixtures:
            for value, expected in zip(frame, want):
                self.assertAlmostEqual(value, expected, delta=1e-6)

    def test_each_call_returns_fresh_copies(self):
        first = layouts.built_in_layouts()
        first[0]["name"] = "mutated"
        first[0]["notes"] = "mutated"
        first[0]["frames"][0] = (0.0, 0.0, 1.0, 1.0)
        first[0]["frames"].append((0.0, 0.0, 1.0, 1.0))
        del first[-1]
        second = layouts.built_in_layouts()
        self.assertEqual(len(second), 9)
        self.assertEqual(second[0]["name"], "Epson 35mm strip — lane 1")
        self.assertEqual(len(second[0]["frames"]), 6)
        self.assertEqual(second[0]["frames"][0], (1.92, 15.12, 24.82, 36.0))
        self.assertIn("register A", second[0]["notes"])

    def test_built_ins_never_appear_in_list_layouts(self):
        """Built-ins are data, never files (list_layouts unchanged)."""
        tmp = make_scratch_dir()
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        layouts_dir = tmp / "layouts"
        self.assertEqual(layouts.list_layouts(layouts_dir), [])
        layouts.built_in_layouts()  # pure data: writes nothing anywhere
        self.assertFalse(layouts_dir.exists())
        self.assertEqual(layouts.list_layouts(layouts_dir), [])


class ClampFramesTests(unittest.TestCase):
    """clamp_frames: in-bounds unchanged, out-of-bounds pulled in."""

    BOUNDS = (215.9, 297.18)

    def test_in_bounds_frames_are_unchanged(self):
        frames = [(10.0, 20.0, 36.0, 24.0), (0.0, 0.0, 215.9, 297.18)]
        self.assertEqual(layouts.clamp_frames(frames, self.BOUNDS), frames)

    def test_out_of_bounds_frames_are_clamped(self):
        clamped = layouts.clamp_frames(
            [(-5.0, -5.0, 30.0, 30.0), (200.0, 10.0, 100.0, 24.0)], self.BOUNDS
        )
        self.assertEqual(clamped[0], (0.0, 0.0, 25.0, 25.0))
        # 215.9 is not exactly representable in binary floating point,
        # so the clamped width is compared per element (15.9 ± 1e-9).
        for value, expected in zip(clamped[1], (200.0, 10.0, 15.9, 24.0)):
            self.assertAlmostEqual(value, expected, places=9)

    def test_oversized_frame_is_shrunk_to_fit(self):
        clamped = layouts.clamp_frames(
            [(0.0, 0.0, 1000.0, 1000.0)], self.BOUNDS
        )
        self.assertEqual(clamped[0], (0.0, 0.0, 215.9, 297.18))

    @unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
    def test_agrees_with_preview_canvas_mm_to_scan_area_v2(self):
        """Pinned: same clamping semantics as preview_canvas (issue #102)."""
        from studio.ui import preview_canvas

        boxes = [
            (10.0, 20.0, 36.0, 24.0),
            (-5.0, -5.0, 30.0, 30.0),
            (200.0, 10.0, 100.0, 24.0),
            (0.0, 0.0, 1000.0, 1000.0),
            (215.0, 296.0, 20.0, 20.0),
            (-50.0, 300.0, 10.0, 10.0),
        ]
        for box in boxes:
            self.assertEqual(
                layouts.clamp_frames([box], self.BOUNDS)[0],
                preview_canvas.mm_to_scan_area_v2(box, self.BOUNDS),
                f"clamp disagreement on {box!r}",
            )


class OriginalsSafetyTests(unittest.TestCase):
    """Hard rule 5: originals are never modified (issue #102)."""

    def test_full_layout_cycle_never_touches_neighbouring_files(self):
        tmp = make_scratch_dir()
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        original = tmp / "original-scan.tiff"
        original.write_bytes(b"II*\x00 precious original scan bytes \xff\xfe")
        before = original.read_bytes()
        layouts_dir = tmp / "layouts"

        path = layouts.save_layout(
            layouts_dir, "Cycle", "Flatbed", [(0.0, 0.0, 36.0, 24.0)]
        )
        layouts.load_layout(layouts_dir, "Cycle")
        layouts.rename_layout(layouts_dir, "Cycle", "Cycle Two")
        self.assertTrue(layouts.delete_layout(layouts_dir, "Cycle Two"))
        self.assertTrue(path.name == "Cycle.json")

        self.assertEqual(original.read_bytes(), before)

    def test_atomic_write_leaves_no_temp_files(self):
        tmp = make_scratch_dir()
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        layouts_dir = tmp / "layouts"
        layouts.save_layout(
            layouts_dir, "One", "Flatbed", [(0.0, 0.0, 36.0, 24.0)]
        )
        layouts.rename_layout(layouts_dir, "One", "Two")
        leftovers = [
            entry.name
            for entry in layouts_dir.iterdir()
            if entry.name.endswith(".tmp")
        ]
        self.assertEqual(leftovers, [])
        self.assertEqual(
            sorted(entry.name for entry in layouts_dir.iterdir()), ["Two.json"]
        )


class DefaultDirTests(unittest.TestCase):
    def test_default_layouts_dir_is_the_documented_path(self):
        self.assertEqual(
            layouts.default_layouts_dir(),
            Path.home() / ".config" / "lumenosity" / "layouts",
        )


if __name__ == "__main__":
    unittest.main()
