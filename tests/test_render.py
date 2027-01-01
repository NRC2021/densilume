"""Issue #72 (PAR-02): recipe rendering, LUT fusion, proxies and files.

Headless and scanner-free. The float-LUT checks use an independent linear
interpolation oracle on every one of the 256 possible 8-bit inputs. File
checks hash the original bytes before and after rendering, and inspect TIFF
tag 270 directly so ImageDescription does not depend on Pillow's ``info``.

Run from the repo root:
    python3 -m unittest tests.test_render -v
"""

import hashlib
import json
import os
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
from studio.ops import film_look, levels, neutral, sharpen
from studio.recipe import Recipe

_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None


def ramp_rgb():
    """A 256x1 RGB image containing every input value in every channel."""
    ramp = Image.new("L", (256, 1))
    ramp.putdata(list(range(256)))
    return Image.merge("RGB", (ramp, ramp, ramp))


def realistic_ops():
    return [
        {"op": "neutral", "v": 1, "gains": [1.15, 0.95, 0.9]},
        {"op": "levels", "v": 1, "black": 10, "mid": 1.4, "white": 240},
    ]


def params(op):
    return {key: value for key, value in op.items() if key not in ("op", "v")}


def sample_float(lut, value):
    """Independent float-table interpolation oracle; never rounds the input."""
    value = min(255.0, max(0.0, value))
    lower = int(value)
    if lower == 255:
        return float(lut[255])
    fraction = value - lower
    return lut[lower] + (lut[lower + 1] - lut[lower]) * fraction


def sequential_float(luts, value):
    current = float(value)
    for lut in luts:
        current = sample_float(lut, current)
    return current


class LutFusionTests(unittest.TestCase):
    def test_fused_lut_matches_sequential_float_on_all_256_inputs(self):
        recipe = Recipe(ops=realistic_ops())
        luts = [
            module.lut(params(op))
            for module, op in zip((neutral, levels), recipe.ops)
        ]

        fused = render_module._compose_luts(luts)

        for channel in range(3):
            for value in range(256):
                with self.subTest(channel=channel, input=value):
                    expected = sequential_float(
                        [op_luts[channel] for op_luts in luts], value
                    )
                    self.assertLessEqual(abs(fused[channel][value] - expected), 0.5)

    def test_realistic_render_fuses_without_intermediate_rounding(self):
        image = ramp_rgb()
        before = image.tobytes()
        recipe = Recipe(ops=realistic_ops())
        luts = [
            module.lut(params(op))
            for module, op in zip((neutral, levels), recipe.ops)
        ]

        rendered, steps = render_module.render(image, recipe)

        self.assertEqual(steps, ["white balance", "levels"])
        for value in range(256):
            for channel in range(3):
                expected = sequential_float(
                    [op_luts[channel] for op_luts in luts], value
                )
                actual = rendered.getpixel((value, 0))[channel]
                self.assertLessEqual(abs(actual - expected), 0.5)
                self.assertEqual(actual, int(round(expected)))
        sequential, _ = oplib.apply_ops(image, recipe.ops)
        self.assertNotEqual(rendered.tobytes(), sequential.tobytes())
        self.assertEqual(image.tobytes(), before)

    def test_l_mode_fusion_uses_the_existing_weighted_gain(self):
        image = ramp_rgb().convert("L")
        recipe = Recipe(ops=realistic_ops())
        gains = recipe.ops[0]["gains"]
        gain = 0.299 * gains[0] + 0.587 * gains[1] + 0.114 * gains[2]
        weighted = [min(255.0, value * gain) for value in range(256)]
        level_lut = levels.lut(params(recipe.ops[1]))[0]

        rendered, steps = render_module.render(image, recipe)

        self.assertEqual(rendered.mode, "L")
        self.assertEqual(steps, ["white balance", "levels"])
        for value in range(256):
            expected = sequential_float([weighted, level_lut], value)
            self.assertLessEqual(abs(rendered.getpixel((value, 0)) - expected), 0.5)

    def test_l_mode_weights_gains_before_clamping_on_all_inputs(self):
        image = ramp_rgb().convert("L")
        recipe = Recipe(
            ops=[
                {"op": "neutral", "v": 1, "gains": [2.0, 0.0, 0.0]},
                {"op": "levels", "v": 1},  # identity, but part of the fused run
            ]
        )
        weighted = [min(255.0, value * (0.299 * 2.0)) for value in range(256)]
        identity = list(map(float, range(256)))

        rendered, _steps = render_module.render(image, recipe)

        for value in range(256):
            expected = sequential_float([weighted, identity], value)
            self.assertLessEqual(abs(rendered.getpixel((value, 0)) - expected), 0.5)
        self.assertEqual(rendered.getpixel((200, 0)), int(round(200 * 0.299 * 2.0)))

    def test_an_op_without_lut_breaks_the_run(self):
        recipe = Recipe(
            ops=[
                realistic_ops()[0],
                {"op": "film_look", "v": 1, "profile": "portra-400", "strength": 0.5},
                realistic_ops()[1],
            ]
        )
        with mock.patch.object(
            neutral, "apply_pil", wraps=neutral.apply_pil
        ) as neutral_apply, mock.patch.object(
            film_look, "apply_pil", wraps=film_look.apply_pil
        ) as look_apply, mock.patch.object(
            levels, "apply_pil", wraps=levels.apply_pil
        ) as levels_apply:
            rendered, steps = render_module.render(ramp_rgb(), recipe)

        self.assertEqual(steps, ["white balance", "film profile", "levels"])
        self.assertEqual(neutral_apply.call_count, 1)
        self.assertEqual(look_apply.call_count, 1)
        self.assertEqual(levels_apply.call_count, 1)
        self.assertEqual(rendered.size, (256, 1))


class RenderTests(unittest.TestCase):
    def test_identity_recipe_returns_an_equal_image_and_touches_nothing(self):
        image = ramp_rgb()
        before = image.tobytes()

        rendered, steps = render_module.render(image, Recipe())

        self.assertIs(rendered, image)
        self.assertEqual(rendered.tobytes(), before)
        self.assertEqual(steps, [])
        self.assertEqual(image.tobytes(), before)

    def test_active_recipe_also_leaves_the_input_untouched(self):
        image = ramp_rgb()
        before = image.tobytes()

        rendered, _steps = render_module.render(image, Recipe(ops=realistic_ops()))

        self.assertIsNot(rendered, image)
        self.assertEqual(image.tobytes(), before)

    def test_upto_zero_is_before_and_upto_n_applies_exactly_n_ops(self):
        image = ramp_rgb()
        recipe = Recipe(
            ops=realistic_ops()
            + [{"op": "sharpen", "v": 1, "amount": 1.2}]
        )

        before, before_steps = render_module.render(image, recipe, upto=0)
        one, one_steps = render_module.render(image, recipe, upto=1)
        two, two_steps = render_module.render(image, recipe, upto=2)
        all_three, all_steps = render_module.render(image, recipe)
        explicit_all, explicit_steps = render_module.render(image, recipe, upto=3)

        self.assertIs(before, image)
        self.assertEqual(before_steps, [])
        self.assertEqual(one_steps, ["white balance"])
        self.assertEqual(one.tobytes(), neutral.apply_pil(image, params(recipe.ops[0])).tobytes())
        self.assertEqual(two_steps, ["white balance", "levels"])
        self.assertEqual(all_steps, ["white balance", "levels", "sharpen"])
        self.assertEqual(explicit_steps, all_steps)
        self.assertEqual(explicit_all.tobytes(), all_three.tobytes())
        expected_sharpen = sharpen.apply_pil(two, params(recipe.ops[2]))
        self.assertEqual(all_three.tobytes(), expected_sharpen.tobytes())

    def test_bad_upto_values_raise_value_error(self):
        image = ramp_rgb()
        recipe = Recipe(ops=realistic_ops())
        for value in (-1, 3, 1.5, True, "1", object()):
            with self.subTest(upto=value), self.assertRaises(ValueError):
                render_module.render(image, recipe, upto=value)

    def test_bad_recipe_image_and_mutated_op_params_raise_value_error(self):
        image = ramp_rgb()
        with self.assertRaises(ValueError):
            render_module.render(image, {"ops": []})
        with self.assertRaises(ValueError):
            render_module.render(object(), Recipe())
        recipe = Recipe(ops=realistic_ops())
        recipe.ops[0]["gains"] = [-0.1, 1.0, 1.0]
        before = image.tobytes()
        with self.assertRaises(ValueError):
            render_module.render(image, recipe)
        self.assertEqual(image.tobytes(), before)


class ProxyTests(unittest.TestCase):
    def test_proxy_is_a_pil_image_bounded_by_max_edge(self):
        image = Image.new("RGB", (200, 100), (20, 40, 60))
        before = image.tobytes()

        proxy = render_module.render_proxy(image, Recipe(), max_edge=50)

        self.assertIsInstance(proxy, Image.Image)
        self.assertEqual(proxy.size, (50, 25))
        self.assertLessEqual(max(proxy.size), 50)
        self.assertEqual(image.size, (200, 100))
        self.assertEqual(image.tobytes(), before)

    def test_proxy_does_not_enlarge_a_small_image(self):
        image = Image.new("RGB", (20, 10), (20, 40, 60))
        proxy = render_module.render_proxy(image, Recipe(), max_edge=50)
        self.assertEqual(proxy.size, image.size)
        self.assertEqual(proxy.tobytes(), image.tobytes())

    def test_bad_proxy_limits_raise_value_error(self):
        image = Image.new("RGB", (20, 10))
        for value in (0, -1, 1.5, True, None, "50"):
            with self.subTest(max_edge=value), self.assertRaises(ValueError):
                render_module.render_proxy(image, Recipe(), max_edge=value)


class RenderFileTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(
            tempfile.mkdtemp(prefix="pn-render-tests-", dir=_SCRATCH_BASE)
        ).resolve()
        self.source = self.tmp / "capture.tiff"
        ramp_rgb().save(self.source, format="TIFF")
        self.source_before = self.source.read_bytes()
        self.recipe = Recipe(ops=realistic_ops(), app="Densilume Studio test")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_writes_tiff_with_recipe_hash_and_preserves_source_bytes(self):
        out = self.tmp / "nested" / "rendered.tiff"

        result = render_module.render_file(self.source, self.recipe, out)

        self.assertTrue(result["success"], result)
        self.assertIsNone(result["error"])
        self.assertEqual(result["backend"], "pil")
        self.assertEqual(result["bits_per_sample"], 8)
        self.assertEqual(result["steps"], ["white balance", "levels"])
        self.assertTrue(result["input_unchanged"])
        self.assertEqual(self.source.read_bytes(), self.source_before)
        # The file carries the new format id, but the hash is worked out
        # with the id recipes had before the rename, so a hash recorded
        # then still matches (issue #420).
        hashed = self.recipe.to_dict()
        self.assertEqual(hashed["schema"], "lumenosity.recipe/1")
        hashed["schema"] = "densilume.recipe/1"
        expected_hash = hashlib.sha256(
            json.dumps(
                hashed,
                sort_keys=True,
                separators=(",", ":"),
                ensure_ascii=False,
            ).encode("utf-8")
        ).hexdigest()
        self.assertEqual(result["recipe_hash"], expected_hash)
        with Image.open(out) as rendered:
            description = rendered.tag_v2.get(270)
            self.assertIsNotNone(description)
            self.assertIn("sha256:" + expected_hash, description)
            self.assertEqual(rendered.size, (256, 1))
            with Image.open(self.source) as source_image:
                expected, _ = render_module.render(source_image, self.recipe)
                self.assertEqual(rendered.tobytes(), expected.tobytes())
        self.assertEqual(self.source.read_bytes(), self.source_before)

    def test_refuses_to_overwrite_source_or_a_resolved_alias(self):
        outputs = (
            self.source,
            self.tmp / "not-created" / ".." / self.source.name,
        )
        for out in outputs:
            with self.subTest(out=out):
                result = render_module.render_file(self.source, self.recipe, out)
                self.assertFalse(result["success"])
                self.assertIn("overwrite", result["error"])
                self.assertIsNone(result["backend"])
                self.assertEqual(self.source.read_bytes(), self.source_before)
                self.assertTrue(result["input_unchanged"])

    def test_refuses_a_symlink_to_the_source(self):
        alias = self.tmp / "alias.tiff"
        try:
            alias.symlink_to(self.source)
        except OSError as exc:
            self.skipTest(f"symlinks unavailable: {exc}")

        result = render_module.render_file(self.source, self.recipe, alias)

        self.assertFalse(result["success"])
        self.assertIn("overwrite", result["error"])
        self.assertEqual(self.source.read_bytes(), self.source_before)

    def test_never_raises_on_bad_paths_inputs_recipes_or_depth(self):
        corrupt = self.tmp / "corrupt.tiff"
        corrupt.write_bytes(b"not an image")
        cases = (
            ("missing source", self.tmp / "missing.tiff", self.recipe, self.tmp / "x.tiff", "8"),
            ("corrupt source", corrupt, self.recipe, self.tmp / "x.tiff", "8"),
            ("none source", None, self.recipe, self.tmp / "x.tiff", "8"),
            ("directory output", self.source, self.recipe, self.tmp, "8"),
            ("bad recipe", self.source, {"ops": []}, self.tmp / "x.tiff", "8"),
            # "48-rgb" was here, but it is a valid recipe depth (issue #156);
            # "64-rgba" still has no render path.
            ("unrenderable depth", self.source, self.recipe, self.tmp / "x.tiff", "64-rgba"),
        )
        for label, src, recipe, out, depth in cases:
            with self.subTest(case=label):
                result = render_module.render_file(src, recipe, out, depth=depth)
                self.assertIsInstance(result, dict)
                self.assertFalse(result["success"])
                self.assertTrue(result["error"])
                self.assertIsNone(result["backend"])
        self.assertEqual(self.source.read_bytes(), self.source_before)

    def test_recipe_depth_ids_render(self):
        """A recipe's output.depth ids map onto this renderer's (issue #156)."""
        for recipe_depth, bits in (("16-gray", 16), ("48-rgb", 16)):
            with self.subTest(depth=recipe_depth):
                out = self.tmp / f"deep-{recipe_depth}.tiff"
                result = render_module.render_file(
                    self.source, self.recipe, out, depth=recipe_depth
                )
                self.assertTrue(result["success"], result)
                self.assertEqual(result["depth"], recipe_depth)
                if result["backend"] == "venv":
                    deepest = result["bits_per_sample"]
                    if isinstance(deepest, (list, tuple)):
                        deepest = max(deepest)
                    self.assertEqual(deepest, bits)
                else:
                    # No venv here: the honest 8-bit fallback, never silent.
                    self.assertIn("8-bit", result["error"])
        self.assertEqual(self.source.read_bytes(), self.source_before)

    def test_unrenderable_recipe_depth_names_the_working_ones(self):
        result = render_module.render_file(
            self.source, self.recipe, self.tmp / "x.tiff", depth="64-rgba"
        )
        self.assertFalse(result["success"])
        self.assertIn("'64-rgba'", result["error"])
        self.assertIn("'16-gray'", result["error"])

    def test_recipe_hash_uses_canonical_utf8_json_and_validates_type(self):
        recipe = Recipe(app="Densilume ☃")
        # Hashed with the format id from before the rename (issue #420).
        hashed = recipe.to_dict()
        self.assertEqual(hashed["schema"], "lumenosity.recipe/1")
        hashed["schema"] = "densilume.recipe/1"
        expected_text = json.dumps(
            hashed, sort_keys=True, separators=(",", ":"), ensure_ascii=False
        )
        self.assertIn("☃", expected_text)
        self.assertEqual(
            render_module.recipe_hash(recipe),
            hashlib.sha256(expected_text.encode("utf-8")).hexdigest(),
        )
        with self.assertRaises(ValueError):
            render_module.recipe_hash({"ops": []})


#: Unequal white-balance gains: per-channel tables that disagree (issue #156).
WARM_NEUTRAL = {"op": "neutral", "v": 1, "gains": [1.3, 1.0, 0.6]}
NEEDS_VENV = unittest.skipUnless(venv_worker.available(), "filmscan venv unavailable")


def colour_fixture():
    """A 64x4 RGB image of mid-grey plus colourful and near-saturated pixels."""
    pixels = []
    for index in range(256):
        if index == 0:
            pixels.append((128, 128, 128))
        else:
            pixels.append((index, (index * 5) % 256, (255 - index * 3) % 256))
    image = Image.new("RGB", (64, 4))
    image.putdata(pixels)
    return image


class GreyDepthTests(unittest.TestCase):
    """Depth "16-gray" is the 8-bit render converted to grey (issue #156).

    Before the fix the deep path converted the source to grey first and sent
    the worker only the red channel's table, so a per-channel recipe gave 166
    on mid-grey instead of 134.
    """

    def setUp(self):
        self.tmp = Path(
            tempfile.mkdtemp(prefix="pn-render-grey-", dir=_SCRATCH_BASE)
        ).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.source = self.tmp / "capture.tiff"
        colour_fixture().save(self.source, format="TIFF")
        self.source_before = self.source.read_bytes()
        self.recipe = Recipe(ops=[
            WARM_NEUTRAL,
            {"op": "levels", "v": 1, "black": 12, "mid": 1.3, "white": 235},
        ])

    def tearDown(self):
        self.assertEqual(self.source.read_bytes(), self.source_before)

    def _expected_grey(self, recipe, source=None):
        with Image.open(source or self.source) as image:
            rendered, _ = render_module.render(image, recipe)
            return list(rendered.convert("L").getdata())

    def test_colour_source_sends_rgb_three_tables_and_grey_output(self):
        """Headless: the request the worker gets, without needing the venv."""
        seen = {}

        def fake_request(op, **kwargs):
            with Image.open(kwargs["input"]) as staged:
                seen["mode"] = staged.mode
            seen.update(kwargs)
            raise venv_worker.VenvWorkerError("stubbed")

        with mock.patch.object(venv_worker, "request", side_effect=fake_request):
            render_module.render_file(
                self.source, self.recipe, self.tmp / "out.tiff", depth="16-gray"
            )
        self.assertEqual(seen["mode"], "RGB")
        self.assertEqual(seen["depth"], "16")
        self.assertIs(seen["grey_output"], True)
        self.assertEqual(seen["luts"], render_module._fused_luts(self.recipe))

    def test_grey_source_sends_one_single_band_table(self):
        grey = self.tmp / "grey.tiff"
        colour_fixture().convert("L").save(grey, format="TIFF")
        seen = {}

        def fake_request(op, **kwargs):
            with Image.open(kwargs["input"]) as staged:
                seen["mode"] = staged.mode
            seen.update(kwargs)
            raise venv_worker.VenvWorkerError("stubbed")

        with mock.patch.object(venv_worker, "request", side_effect=fake_request):
            render_module.render_file(grey, self.recipe, self.tmp / "out.tiff", depth="16")
        self.assertEqual(seen["mode"], "L")
        self.assertNotIn("grey_output", seen)
        self.assertEqual(len(seen["luts"]), 1)

    def test_fallback_converts_to_grey_after_the_render(self):
        target = self.tmp / "fallback.tiff"
        with mock.patch.object(
            venv_worker, "request", side_effect=venv_worker.VenvWorkerError("no venv")
        ):
            result = render_module.render_file(
                self.source, self.recipe, target, depth="16-gray"
            )
        self.assertTrue(result["success"], result)
        self.assertEqual(result["backend"], "pil")
        self.assertIn("8-bit", result["error"])
        with Image.open(target) as written:
            self.assertEqual(written.mode, "L")
            self.assertEqual(list(written.getdata()), self._expected_grey(self.recipe))

    def test_forty_eight_bit_requests_carry_no_grey_flag(self):
        seen = {}

        def fake_request(op, **kwargs):
            seen.update(kwargs)
            raise venv_worker.VenvWorkerError("stubbed")

        with mock.patch.object(venv_worker, "request", side_effect=fake_request):
            render_module.render_file(
                self.source, self.recipe, self.tmp / "out.tiff", depth="48-rgb"
            )
        self.assertNotIn("grey_output", seen)
        self.assertEqual(len(seen["luts"]), 3)

    @NEEDS_VENV
    def test_per_channel_recipe_matches_the_8_bit_render_then_grey(self):
        for recipe in (Recipe(ops=[WARM_NEUTRAL]), self.recipe):
            with self.subTest(ops=[op["op"] for op in recipe.ops]):
                target = self.tmp / f"deep-{len(recipe.ops)}.tiff"
                result = render_module.render_file(
                    self.source, recipe, target, depth="16-gray"
                )
                self.assertTrue(result["success"], result)
                self.assertEqual(result["backend"], "venv", result)
                self.assertEqual(result["bits_per_sample"], 16)
                with Image.open(target) as written:
                    self.assertEqual(written.mode, "I;16")
                    deep = list(written.getdata())
                expected = self._expected_grey(recipe)
                # The 8-bit reference rounds each channel and then the grey
                # value; the deep render rounds once. One 8-bit step covers it.
                worst = max(abs(d / 257.0 - e) for d, e in zip(deep, expected))
                self.assertLessEqual(worst, 1.0)
                if len(recipe.ops) == 1:
                    # Luz's mid-grey case: 134, never the red-only 166.
                    self.assertEqual(round(deep[0] / 257.0), 134)

    @NEEDS_VENV
    def test_grey_source_matches_the_8_bit_grey_render(self):
        grey = self.tmp / "grey.tiff"
        colour_fixture().convert("L").save(grey, format="TIFF")
        target = self.tmp / "deep-grey.tiff"
        result = render_module.render_file(grey, self.recipe, target, depth="16")
        self.assertTrue(result["success"], result)
        self.assertEqual(result["backend"], "venv", result)
        with Image.open(target) as written:
            deep = list(written.getdata())
        expected = self._expected_grey(self.recipe, source=grey)
        worst = max(abs(d / 257.0 - e) for d, e in zip(deep, expected))
        self.assertLessEqual(worst, 1.0)

    @NEEDS_VENV
    def test_worker_refuses_a_bad_grey_flag(self):
        staged = self.tmp / "rgb.tiff"
        colour_fixture().save(staged, format="TIFF")
        identity = [[float(v) for v in range(256)] for _ in range(3)]
        for depth, flag in (("48", True), ("16", "yes")):
            with self.subTest(depth=depth, flag=flag):
                with self.assertRaises(venv_worker.VenvWorkerError):
                    venv_worker.request(
                        "render",
                        input=str(staged),
                        output=str(self.tmp / "bad.tiff"),
                        depth=depth,
                        description="test. Capture is 8-bit",
                        luts=identity,
                        grey_output=flag,
                    )


if __name__ == "__main__":
    unittest.main()
