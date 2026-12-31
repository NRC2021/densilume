"""Issue #200: a damaged settings file or preset never crashes or stalls.

A ``.densilume.json`` sidecar or a preset with one damaged value must be
set aside as unreadable, never crash the Edit pane or freeze a render:

- a number too large for a float (a 400-digit int) is rejected with
  ``ValueError``, not ``OverflowError``, so the sidecar loads as
  "corrupt" (default settings plus the note) and the preset is skipped;
- a retouch stroke's radius below the brush's smallest size
  (``retouch.MIN_RADIUS``) is rejected when validated, before any
  render.

The pure tests run headless. The Edit pane and Presets toolbar tests
skip without a display. No scanner and no installed tool is touched.

Issue: https://github.com/NRC2021/densilume/issues/200

Run from the repo root:

    xvfb-run -a python3 -m unittest tests.test_damaged_values -v
"""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from PIL import Image  # noqa: E402

import studio.ops as ops  # noqa: E402
from studio import adjust, edit_io, presets, recipe  # noqa: E402
from studio.ops import _schema  # noqa: E402
from tests import gui_harness  # noqa: E402

_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None

#: A 400-digit int: valid JSON, but too large for a float.
HUGE = 10**399

RETOUCH = ops.get("retouch")


def make_scratch_dir() -> Path:
    """A private throwaway directory for one test."""
    return Path(tempfile.mkdtemp(prefix="pn-damaged-", dir=_SCRATCH_BASE)).resolve()


def heal_stroke(radius):
    return {"mode": "heal", "points": [[0.5, 0.5]], "radius": radius, "hardness": 0.5}


def write_damaged_sidecar(src):
    """A sidecar for ``src`` whose sharpen amount is a 400-digit number."""
    data = recipe.Recipe(
        ops=[{"op": "sharpen", "v": 1, "amount": 1.0}],
        source=recipe.source_from_file(src),
    ).to_dict()
    data["ops"][0]["amount"] = HUGE
    path = recipe.sidecar_path(src)
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def write_damaged_preset(directory, name="Damaged"):
    """A preset file whose sharpen amount is a 400-digit number."""
    directory.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema": presets.SCHEMA,
        "name": name,
        "ops": [{"op": "sharpen", "v": 1, "amount": HUGE}],
    }
    path = directory / presets.preset_filename(name)
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


class HugeNumberTests(unittest.TestCase):
    """A number too large for a float is a ValueError everywhere."""

    def test_number_and_integer_reject_a_huge_int(self):
        with self.assertRaises(ValueError):
            adjust._number(HUGE, "amount", 0.0, 10.0)
        with self.assertRaises(ValueError):
            adjust._number(-HUGE, "amount", 0.0, 10.0)
        with self.assertRaises(ValueError):
            adjust._integer(HUGE, "black", 0, 255)

    def test_every_param_kind_rejects_a_huge_int(self):
        cases = {
            "number": {"op": "sharpen", "v": 1, "amount": HUGE},
            "int": {"op": "grain", "v": 1, "strength": HUGE},
            "number3": {"op": "neutral", "v": 1, "gains": [1.0, HUGE, 1.0]},
            "levels channel": {
                "op": "levels", "v": 1, "black": 0, "mid": 1.0, "white": 255,
                "r": [0, HUGE, 255],
            },
            "points": {
                "op": "curves", "v": 1,
                "master": [[0, 0], [128, HUGE], [255, 255]],
            },
            "retouch radius": {"op": "retouch", "v": 1, "strokes": [heal_stroke(HUGE)]},
        }
        for label, op in cases.items():
            with self.subTest(case=label), self.assertRaises(ValueError):
                ops.validate_op(op)

    def test_points_schema_rejects_a_huge_int(self):
        param = _schema.Param("pts", "points", 0, None, [])
        with self.assertRaises(ValueError):
            _schema.check_params("x", {"pts": [[0, HUGE]]}, (param,))


class DamagedSidecarTests(unittest.TestCase):
    def setUp(self):
        self.tmp = make_scratch_dir()
        self.src = self.tmp / "a.tiff"
        Image.new("RGB", (16, 12), (120, 90, 60)).save(self.src)
        self.src_bytes = self.src.read_bytes()
        self.sidecar = write_damaged_sidecar(self.src)
        self.sidecar_bytes = self.sidecar.read_bytes()

    def tearDown(self):
        self.assertEqual(self.src.read_bytes(), self.src_bytes)
        self.assertEqual(self.sidecar.read_bytes(), self.sidecar_bytes)

    def test_sidecar_with_a_huge_number_loads_as_corrupt(self):
        """Issue #200: default settings plus the note, never an error."""
        loaded = recipe.load_sidecar(self.src)
        self.assertEqual(loaded["status"], "corrupt")
        self.assertEqual(loaded["recipe"].ops, [])
        self.assertTrue(loaded["message"])
        with self.assertRaises(ValueError):
            recipe.load(self.sidecar)

    def test_open_for_edit_gives_defaults_and_the_note(self):
        found, note = edit_io.open_for_edit(self.src)
        self.assertEqual(found.ops, [])
        self.assertEqual(
            note,
            f"Saved settings for {self.src.name} could not be read — starting from defaults",
        )


class DamagedPresetTests(unittest.TestCase):
    def setUp(self):
        self.dir = make_scratch_dir() / "presets"
        presets.save_preset(self.dir, "Good", [{"op": "grain", "v": 1, "strength": 2}])
        write_damaged_preset(self.dir)

    def test_damaged_preset_is_skipped_by_the_list(self):
        self.assertEqual(presets.list_presets(self.dir), ["Good"])

    def test_loading_a_damaged_preset_is_a_value_error(self):
        with self.assertRaises(ValueError):
            presets.load_preset(self.dir, "Damaged")


class RetouchRadiusTests(unittest.TestCase):
    def test_a_near_zero_radius_is_rejected(self):
        """Issue #200: radius 1e-7 used to pass and stall the render."""
        with self.assertRaises(ValueError):
            RETOUCH.validate({"strokes": [heal_stroke(1e-7)]})
        with self.assertRaises(ValueError):
            ops.validate_op({"op": "retouch", "v": 1, "strokes": [heal_stroke(1e-7)]})

    def test_just_below_the_minimum_is_rejected(self):
        with self.assertRaises(ValueError):
            RETOUCH.validate({"strokes": [heal_stroke(RETOUCH.MIN_RADIUS * 0.999)]})

    def test_the_minimum_is_the_brush_slider_minimum_and_is_accepted(self):
        self.assertEqual(RETOUCH.MIN_RADIUS, 0.005)
        checked = RETOUCH.validate({"strokes": [heal_stroke(RETOUCH.MIN_RADIUS)]})
        self.assertEqual(checked["strokes"][0]["radius"], RETOUCH.MIN_RADIUS)

    def test_sidecar_with_a_tiny_radius_loads_as_corrupt(self):
        tmp = make_scratch_dir()
        src = tmp / "a.tiff"
        Image.new("RGB", (16, 12), (1, 2, 3)).save(src)
        data = recipe.Recipe(
            ops=[{"op": "retouch", "v": 1, "strokes": [heal_stroke(0.02)]}],
            source=recipe.source_from_file(src),
        ).to_dict()
        data["ops"][0]["strokes"][0]["radius"] = 1e-7
        recipe.sidecar_path(src).write_text(json.dumps(data), encoding="utf-8")
        self.assertEqual(recipe.load_sidecar(src)["status"], "corrupt")


class _GtkCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            import gi

            gi.require_version("Gtk", "4.0")
            gi.require_version("Adw", "1")
            from gi.repository import Gtk
        except Exception as exc:  # pragma: no cover - env dependent
            raise unittest.SkipTest(f"GTK/libadwaita unavailable: {exc}")
        if not Gtk.init_check():
            raise unittest.SkipTest("no display available for GUI tests")
        try:
            Gtk.Window()  # canary: some setups pass init_check but fail here
        except RuntimeError as exc:
            raise unittest.SkipTest(f"display unusable: {exc}")


class EditPaneDamagedSidecarTests(_GtkCase):
    def setUp(self):
        # The pane loads the file and counts its histogram on worker
        # threads: let that land here, never in a later test (#403).
        gui_harness.finish_work_before_cleanup(self)

    def test_edit_pane_opens_the_file_with_defaults_and_the_note(self):
        """Issue #200: the Edit pane opens the file without an error."""
        from studio.ui.edit_page import EditPage

        tmp = make_scratch_dir()
        src = tmp / "a.tiff"
        Image.new("RGB", (32, 24), (120, 90, 60)).save(src)
        before = src.read_bytes()
        write_damaged_sidecar(src)
        with mock.patch(
            "studio.render.render_proxy", side_effect=lambda image, recipe: image
        ):
            page = EditPage(presets_dir=tmp / "presets")
            toasts = []
            page.show_toast = toasts.append
            self.assertEqual(page.open_files([str(src)]), 1)
        self.assertEqual(page._docs[str(src)]["recipe"].ops, [])
        self.assertIn(
            f"Saved settings for {src.name} could not be read — starting from defaults",
            toasts,
        )
        self.assertEqual(src.read_bytes(), before)

    def test_retouch_brush_minimum_matches_the_op(self):
        from studio.ui import retouch_brush

        self.assertEqual(retouch_brush.RADIUS_MIN, RETOUCH.MIN_RADIUS)


class PresetsToolbarDamagedPresetTests(_GtkCase):
    def test_toolbar_builds_and_skips_the_damaged_preset(self):
        """Issue #200: a damaged preset no longer stops the toolbar."""
        from studio.recipe_edit import RecipeClipboard
        from studio.ui.recipe_toolbar import RecipeToolbar

        directory = make_scratch_dir() / "presets"
        presets.save_preset(directory, "Good", [{"op": "grain", "v": 1, "strength": 2}])
        write_damaged_preset(directory)
        toolbar = RecipeToolbar(
            get_recipe=lambda: recipe.Recipe(),
            set_recipe=lambda _recipe: None,
            notify=lambda _message: None,
            clipboard=RecipeClipboard(),
            presets_dir=directory,
        )
        self.assertEqual(toolbar.refresh_presets(), ["Good"])
        self.assertEqual([b.get_label() for b in toolbar._preset_buttons], ["Good"])


if __name__ == "__main__":
    unittest.main()
