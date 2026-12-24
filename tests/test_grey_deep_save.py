"""Issue #290 — a colour op on a grey file no longer forces a 16-bit save down to 8-bit.

Colour balance, saturation (with vibrance) and selective colour (#350) leave a one-channel grey
(``L``) image unchanged, and their panels lock on a grey file, but they
can still reach its settings through a paste, a preset or Apply Preset to
All Files. Before the fix, a 16/48-bit save of such a file refused them
("cannot be rendered at depth 16/48 yet") and fell back to 8 bits. The
deep save now skips the ops that declare ``LEAVES_GREY_UNCHANGED`` when it
renders a one-channel file; every other op without a 16-bit path still
falls back to 8 bits with its note, and the recipe is never changed.

The 16-bit source is built with ``studio.depth.convert_depth`` (the app's
own "16-gray" upconversion), and its bytes are checked after every test.
The headless tests stub the venv worker; the ``@NEEDS_VENV`` ones write
real 16-bit files through it and skip without the filmscan venv. No
scanner and no installed tool is ever touched.

Issue #350 adds selective colour to the same list: it returns a grey
image unchanged too (its first step), so it declares the same attribute.
Issue #359 adds ``Convert to black and white`` (``to_grey``): an ``L`` image
comes back as an equal copy whatever its ``output`` says.

Issues: https://github.com/NRC2021/densilume/issues/290
        https://github.com/NRC2021/densilume/issues/350
        https://github.com/NRC2021/densilume/issues/359

Run from the repo root:

    python3 -m unittest tests.test_grey_deep_save -v
"""

import os
import random
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import studio.ops as oplib
import studio.render as render_module
import studio.venv_worker as venv_worker
from studio import depth
from studio.edit_io import save_edit
from studio.recipe import Recipe

_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None
NEEDS_VENV = unittest.skipUnless(venv_worker.available(), "filmscan venv unavailable")

LEVELS = {"op": "levels", "v": 1, "black": 10, "mid": 1.3, "white": 240}
COLOUR_BALANCE = {
    "op": "color_balance",
    "v": 1,
    "shadows": [40.0, -20.0, 10.0],
    "midtones": [-30.0, 25.0, -15.0],
    "highlights": [0.0, 0.0, 50.0],
    "preserve_luminosity": False,
}
SATURATION = {"op": "saturation", "v": 1, "saturation": 0.6, "vibrance": 0.8}
SELECTIVE = {
    "op": "selective_color",
    "v": 1,
    "red_hue": 30.0,
    "red_saturation": 0.5,
    "blue_lightness": -0.4,
}
TO_GREY = {"op": "to_grey", "v": 1, "red": 0.6, "blue": -0.5, "output": "rgb"}
#: White balance with very different gains (Luz's case on PR #364).
WHITE_BALANCE = {"op": "neutral", "v": 1, "gains": [1.3, 1.0, 0.7]}
#: Changes grey pixels and has no 16-bit path (no ``lut``).
SHARPEN = {"op": "sharpen", "v": 1, "amount": 2.0}


def write_grey_source(path) -> Path:
    """An 8-bit "L" TIFF holding every tone 0..255 plus seeded noise."""
    rng = random.Random(290)
    image = Image.new("L", (64, 48))
    image.putdata([(i if i < 256 else rng.randrange(256)) for i in range(64 * 48)])
    image.save(path, format="TIFF")
    return Path(path)


def upconvert(source, target) -> Path:
    """The app's own "16-gray" upconversion of ``source``."""
    result = depth.convert_depth(str(source), str(target), "16-gray")
    assert result["success"], result
    return Path(target)


def deep_recipe(ops, output_depth="16-gray"):
    return Recipe(ops=[dict(op) for op in ops], output={"depth": output_depth})


class GreyDeepSaveTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(
            tempfile.mkdtemp(prefix="pn-grey-deep-", dir=_SCRATCH_BASE)
        ).resolve()
        self.source8 = write_grey_source(self.tmp / "grey.tiff")
        self.source16 = upconvert(self.source8, self.tmp / "grey16.tiff")
        self.before = self.source16.read_bytes()

    def tearDown(self):
        try:
            self.assertEqual(
                self.source16.read_bytes(), self.before, "16-bit source was modified"
            )
        finally:
            shutil.rmtree(self.tmp, ignore_errors=True)

    def _requests(self, recipe, render_depth, source=None):
        """Render through a stubbed worker; return (result, the request kwargs)."""
        seen = {}

        def fake_request(command, **kwargs):
            seen.update(kwargs)
            return {"bits_per_sample": 16}

        with mock.patch.object(venv_worker, "request", side_effect=fake_request):
            result = render_module.render_file(
                str(source or self.source16),
                recipe,
                str(self.tmp / f"out-{len(os.listdir(self.tmp))}.tiff"),
                depth=render_depth,
            )
        return result, seen

    # --- headless: what the worker is asked to do ------------------------

    def test_colour_balance_on_grey_sends_levels_alone(self):
        """Fails before #290: 8-bit fallback, 'cannot be rendered at depth 16/48'."""
        for render_depth in ("16-gray", "48-rgb"):
            with self.subTest(depth=render_depth):
                result, seen = self._requests(
                    deep_recipe([LEVELS, COLOUR_BALANCE]), render_depth
                )
                _, levels_only = self._requests(deep_recipe([LEVELS]), render_depth)
                self.assertTrue(result["success"], result)
                self.assertIsNone(result["error"])
                self.assertEqual(result["backend"], "venv")
                self.assertEqual(result["bits_per_sample"], 16)
                self.assertEqual(seen["luts"], levels_only["luts"])
                self.assertEqual(result["steps"], ["levels", "colour balance"])

    def test_saturation_and_vibrance_on_grey_send_levels_alone(self):
        for render_depth in ("16-gray", "48-rgb"):
            with self.subTest(depth=render_depth):
                result, seen = self._requests(
                    deep_recipe([LEVELS, SATURATION]), render_depth
                )
                _, levels_only = self._requests(deep_recipe([LEVELS]), render_depth)
                self.assertTrue(result["success"], result)
                self.assertIsNone(result["error"])
                self.assertEqual(result["backend"], "venv")
                self.assertEqual(seen["luts"], levels_only["luts"])

    def test_colour_ops_on_a_colour_file_still_fall_back(self):
        """Only a one-channel file skips them: on RGB they change pixels."""
        rgb = self.tmp / "colour.tiff"
        with Image.open(self.source8) as grey:
            Image.merge("RGB", (grey, grey.rotate(90), grey.rotate(180))).save(rgb)
        for op in (COLOUR_BALANCE, SATURATION, SELECTIVE, TO_GREY):
            with self.subTest(op=op["op"]):
                result, seen = self._requests(deep_recipe([LEVELS, op]), "16-gray", rgb)
                self.assertEqual(seen, {}, "the worker must not be asked")
                self.assertEqual(result["backend"], "pil")
                self.assertEqual(result["bits_per_sample"], 8)
                self.assertIn(repr(op["op"]), result["error"])
                self.assertIn("8-bit", result["error"])

    def test_selective_colour_on_grey_sends_levels_alone(self):
        """Issue #350. Fails before the fix: 8-bit fallback and a depth note."""
        for render_depth in ("16-gray", "48-rgb"):
            with self.subTest(depth=render_depth):
                result, seen = self._requests(
                    deep_recipe([LEVELS, SELECTIVE]), render_depth
                )
                _, levels_only = self._requests(deep_recipe([LEVELS]), render_depth)
                self.assertTrue(result["success"], result)
                self.assertIsNone(result["error"])
                self.assertEqual(result["backend"], "venv")
                self.assertEqual(result["bits_per_sample"], 16)
                self.assertEqual(seen["luts"], levels_only["luts"])
                self.assertEqual(result["steps"], ["levels", "selective colour"])

    def test_convert_to_black_and_white_on_grey_sends_levels_alone(self):
        """Issue #359. Fails before the fix: 8-bit fallback and a depth note."""
        for render_depth in ("16-gray", "48-rgb"):
            for output in oplib.get("to_grey").OUTPUTS:
                with self.subTest(depth=render_depth, output=output):
                    op = {**TO_GREY, "output": output}
                    result, seen = self._requests(
                        deep_recipe([LEVELS, op]), render_depth
                    )
                    _, levels_only = self._requests(
                        deep_recipe([LEVELS]), render_depth
                    )
                    self.assertTrue(result["success"], result)
                    self.assertIsNone(result["error"])
                    self.assertEqual(result["backend"], "venv")
                    self.assertEqual(result["bits_per_sample"], 16)
                    self.assertEqual(seen["luts"], levels_only["luts"])
                    self.assertEqual(
                        result["steps"], ["levels", "colour to grey"]
                    )

    def test_white_balance_on_grey_at_48_bits_sends_three_equal_tables(self):
        """PR #364 review. Fails before the fix: three different tables, a tinted file.

        A grey file staged as RGB for a 48-bit save must get the same
        single-band table in all three channels, the one the 16-bit grey
        save and the 8-bit engine use, with and without Convert to black
        and white. Before, white balance's three tables went out as they
        were, so the saved "grey" came out tinted, with no note.
        """
        for ops in ([WHITE_BALANCE, LEVELS], [WHITE_BALANCE, LEVELS, TO_GREY]):
            names = [op["op"] for op in ops]
            with self.subTest(ops=names):
                result, seen = self._requests(deep_recipe(ops, "48-rgb"), "48-rgb")
                _, grey16 = self._requests(deep_recipe(ops), "16-gray")
                self.assertTrue(result["success"], result)
                self.assertEqual(result["backend"], "venv")
                self.assertEqual(len(seen["luts"]), 3)
                red, green, blue = seen["luts"]
                self.assertEqual(red, green)
                self.assertEqual(green, blue)
                self.assertEqual(seen["luts"], [grey16["luts"][0]] * 3)

    def test_grey_op_that_changes_pixels_still_falls_back_with_its_note(self):
        """An op with no 16-bit path that DOES change grey pixels: 8 bits, noted."""
        recipe = deep_recipe(
            [LEVELS, COLOUR_BALANCE, SELECTIVE, TO_GREY, SATURATION, SHARPEN]
        )
        result = save_edit(str(self.source16), recipe)
        self.assertTrue(result["ok"], result["message"])
        self.assertIn("'sharpen'", result["message"])
        self.assertIn("cannot be rendered at depth 16/48 yet", result["message"])
        self.assertIn("8-bit", result["message"])
        with Image.open(result["render"]) as saved:
            self.assertEqual(saved.mode, "L")
            got = saved.tobytes()
        with Image.open(self.source8) as eight:
            expected, _ = render_module.render(eight, deep_recipe([LEVELS, SHARPEN]))
        self.assertEqual(got, expected.tobytes())

    def test_recipe_is_not_changed(self):
        """The colour ops stay in the saved sidecar (issue Assumption 2)."""
        from studio.recipe import load_sidecar

        recipe = deep_recipe([LEVELS, COLOUR_BALANCE, SELECTIVE, TO_GREY, SATURATION])
        with mock.patch.object(
            venv_worker, "request", return_value={"bits_per_sample": 16}
        ):
            result = save_edit(str(self.source16), recipe)
        self.assertTrue(result["ok"], result["message"])
        self.assertEqual(result["message"], "")
        sidecar = load_sidecar(str(self.source16))
        self.assertEqual(sidecar["status"], "loaded")
        self.assertEqual(sidecar["recipe"].ops, recipe.ops)
        self.assertEqual(
            [op["op"] for op in sidecar["recipe"].ops],
            ["levels", "color_balance", "selective_color", "to_grey", "saturation"],
        )

    # --- the ops' own declaration ----------------------------------------

    def test_only_the_documented_colour_ops_declare_it(self):
        declared = sorted(
            op_id
            for op_id, module in oplib.REGISTRY.items()
            if getattr(module, "LEAVES_GREY_UNCHANGED", False) is True
        )
        self.assertEqual(
            declared, ["color_balance", "saturation", "selective_color", "to_grey"]
        )

    def test_the_declaration_is_true_for_their_strongest_settings(self):
        with Image.open(self.source8) as grey:
            grey.load()
            for op in (
                COLOUR_BALANCE,
                {**COLOUR_BALANCE, "preserve_luminosity": True},
                SATURATION,
                {"op": "saturation", "v": 1, "saturation": -1.0, "vibrance": 1.0},
            ):
                with self.subTest(op=op):
                    module = oplib.get(op["op"])
                    params = {k: v for k, v in op.items() if k not in ("op", "v")}
                    out = module.apply_pil(grey, params)
                    self.assertEqual(out.mode, "L")
                    self.assertEqual(out.tobytes(), grey.tobytes())

    def test_selective_colour_leaves_grey_unchanged_at_every_setting(self):
        """Issue #350: the promise behind the declaration, at the extremes."""
        from studio.ops import selective_color as sc

        def every(value):
            return {
                f"{name}_{adj}": value * (180.0 if adj == "hue" else 1.0)
                for name in sc.RANGES
                for adj in sc.ADJUSTMENTS
            }

        settings = [
            {},
            every(1.0),
            every(-1.0),
            {"custom1_center": 0.0, "custom2_center": 360.0, "width": 10.0,
             **every(1.0)},
            {"custom1_center": 123.0, "custom2_center": 301.0, "width": 180.0,
             **every(-1.0)},
        ]
        for name in sc.RANGES:
            for adj in sc.ADJUSTMENTS:
                for value in (1.0, -1.0):
                    scale = 180.0 if adj == "hue" else 1.0
                    settings.append({f"{name}_{adj}": value * scale})
        with Image.open(self.source8) as grey:
            grey.load()
            for params in settings:
                out = sc.apply_pil(grey, params)
                self.assertEqual(out.mode, "L", params)
                self.assertEqual(out.tobytes(), grey.tobytes(), params)
                self.assertIsNot(out, grey)

    def test_to_grey_leaves_grey_unchanged_at_every_setting(self):
        """Issue #359: the promise behind the declaration, at the extremes."""
        from studio.ops import to_grey

        settings = []
        for output in to_grey.OUTPUTS:
            settings.append({"output": output})
            for name in to_grey.PRESETS:
                settings.append({**to_grey.preset(name), "output": output})
            for name in to_grey.RANGES:
                for value in (1.0, -1.0):
                    settings.append({name: value, "output": output})
            settings.append({name: 1.0 for name in to_grey.RANGES} | {"output": output})
            settings.append({name: -1.0 for name in to_grey.RANGES} | {"output": output})
        with Image.open(self.source8) as grey:
            grey.load()
            for params in settings:
                out = to_grey.apply_pil(grey, params)
                self.assertEqual(out.mode, "L", params)
                self.assertEqual(out.tobytes(), grey.tobytes(), params)
                self.assertIsNot(out, grey)

    # --- real 16-bit files through the filmscan venv ---------------------

    def _save_deep(self, ops):
        result = save_edit(str(self.source16), deep_recipe(ops))
        self.assertTrue(result["ok"], result["message"])
        with Image.open(result["render"]) as saved:
            return result, saved.mode, saved.tobytes()

    @NEEDS_VENV
    def test_real_16_bit_save_equals_levels_alone(self):
        """Acceptance: 16 bits, same pixels as levels alone (colour balance, saturation)."""
        _, levels_mode, levels_bytes = self._save_deep([LEVELS])
        self.assertEqual(levels_mode, "I;16")
        for extra in (
            [COLOUR_BALANCE],
            [SATURATION],
            [SELECTIVE],
            [TO_GREY],
            [COLOUR_BALANCE, SELECTIVE, TO_GREY, SATURATION],
        ):
            with self.subTest(ops=[op["op"] for op in extra]):
                result, mode, data = self._save_deep([LEVELS, *extra])
                self.assertEqual(result["message"], "")
                self.assertEqual(mode, "I;16")
                self.assertEqual(data, levels_bytes)


if __name__ == "__main__":
    unittest.main()
