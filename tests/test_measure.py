"""Densitometer measurements and the ``densitometer`` op (issue #81).

Covers ``studio/measure.py`` (sampling, radius averaging, edge clamping,
RGB / % / HSL / LAB / density against hand-computed and published
fixtures, the ValueError contract) and ``studio/ops/densitometer.py``
(the schema, never changing pixels on the 8-bit and the deep render
paths, no processing step, the frozen golden scan path, file-specific
points, and pinned points surviving a save and reload). Originals are
compared byte for byte before and after. No scanner, no installed
converter and no GTK is needed; the GUI tests live in
``tests/test_densitometer_view.py``.

Issue: https://github.com/NRC2021/densilume/issues/81

Run from the repo root:

    python3 -m unittest tests.test_measure -v
"""

import hashlib
import json
import math
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image, ImageCms

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import studio.ops as ops  # noqa: E402
import studio.render as render_module  # noqa: E402
from studio import edit_io, jobs, measure, recipe, recipe_edit  # noqa: E402
from studio.ops import densitometer  # noqa: E402
from studio.recipe import Recipe  # noqa: E402

_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None

#: Published sRGB -> CIE LAB values, reference white D50 (ICC PCS),
#: Bradford-adapted sRGB primaries: CSS Color Module Level 4 sample code
#: and Bruce Lindbloom's colour calculator agree on these to 0.01. The
#: greys are the CIE formula by hand: Y = ((v/255 + 0.055)/1.055)^2.4,
#: L* = 116 Y^(1/3) - 16, a* = b* = 0.
PUBLISHED_LAB_D50 = {
    (255, 255, 255): (100.0, 0.0, 0.0),
    (0, 0, 0): (0.0, 0.0, 0.0),
    (128, 128, 128): (53.585, 0.0, 0.0),
    (255, 0, 0): (54.29, 80.81, 69.89),
    (0, 255, 0): (87.82, -79.27, 80.99),
    (0, 0, 255): (29.57, 68.29, -112.03),
}

D50_WHITE = (0.9642, 1.0, 0.8249)


def make_scratch_dir():
    return Path(tempfile.mkdtemp(prefix="pn-measure-", dir=_SCRATCH_BASE)).resolve()


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def ramp(size=(6, 5)):
    """A 6x5 RGB fixture: R = 10*x, G = 10*y, B = 10*x + 10*y."""
    width, height = size
    image = Image.new("RGB", size)
    for y in range(height):
        for x in range(width):
            image.putpixel((x, y), (10 * x, 10 * y, 10 * x + 10 * y))
    return image


def scene(size=(48, 32)):
    """A structured RGB scene so spatial ops actually change pixels."""
    image = Image.new("RGB", size)
    width, height = size
    for y in range(height):
        for x in range(width):
            image.putpixel(
                (x, y),
                ((x * 37 + y * 11) % 256, (x * 5 + y * 29) % 256, (x * y * 3) % 256),
            )
    return image


def delta_e(first, second):
    return math.dist(first, second)


POINTS = [[0.25, 0.5, 3], [1.0, 0.0, 1], [0.0, 1.0, 5]]


def densitometer_op(points=None):
    return {"op": "densitometer", "v": 1, "points": POINTS if points is None else points}


LEVELS = {"op": "levels", "v": 1, "black": 12, "mid": 1.2, "white": 240}
SHARPEN = {"op": "sharpen", "v": 1, "amount": 1.5}


class SamplingTests(unittest.TestCase):
    def test_radius_one_is_the_pixel_itself(self):
        image = ramp()
        self.assertEqual(measure.sample(image, 2, 3, 1), (20.0, 30.0, 50.0))
        # Pixel i covers [i, i + 1): a fractional coordinate floors.
        self.assertEqual(measure.sample(image, 2.99, 3.5, 1), (20.0, 30.0, 50.0))

    def test_radius_three_averages_the_3x3_box(self):
        # Box x 1..3, y 1..3: mean R = 20, G = 20, B = 40 (hand-computed).
        self.assertEqual(measure.sample(ramp(), 2, 2, 3), (20.0, 20.0, 40.0))

    def test_radius_five_averages_the_5x5_box(self):
        # Box x 0..4, y 0..4: mean R = 20, G = 20, B = 40.
        self.assertEqual(measure.sample(ramp(), 2, 2, 5), (20.0, 20.0, 40.0))

    def test_the_box_is_clamped_at_the_edges(self):
        image = ramp()
        # Corner (0, 0), 3x3 -> only x 0..1, y 0..1: R = 5, G = 5, B = 10.
        self.assertEqual(measure.sample(image, 0, 0, 3), (5.0, 5.0, 10.0))
        # Corner (5, 4), 5x5 -> x 3..5, y 2..4: R = 40, G = 30, B = 70.
        self.assertEqual(measure.sample(image, 5, 4, 5), (40.0, 30.0, 70.0))

    def test_an_average_is_not_rounded(self):
        image = Image.new("RGB", (2, 1))
        image.putpixel((0, 0), (0, 1, 2))
        image.putpixel((1, 0), (1, 2, 4))
        self.assertEqual(measure.sample(image, 0, 0, 3), (0.5, 1.5, 3.0))

    def test_grey_and_alpha_images(self):
        self.assertEqual(
            measure.sample(Image.new("L", (3, 3), 77), 1, 1, 3), (77.0, 77.0, 77.0)
        )
        self.assertEqual(
            measure.sample(Image.new("RGBA", (3, 3), (1, 2, 3, 0)), 1, 1, 1),
            (1.0, 2.0, 3.0),
        )

    def test_sampling_never_modifies_the_image(self):
        image = scene()
        before = image.tobytes()
        for radius in measure.RADII:
            measure.sample(image, 10, 10, radius)
            measure.sample_normalised(image, 0.5, 0.5, radius)
        self.assertEqual(image.tobytes(), before)

    def test_normalised_points_land_on_the_same_place_at_any_scale(self):
        u, v = measure.normalise_point(30.5, 20.0, (120, 80))
        self.assertEqual((u, v), (30.5 / 120, 0.25))
        self.assertEqual(measure.pixel_of(u, v, (120, 80)), (30, 20))
        self.assertEqual(measure.pixel_of(u, v, (60, 40)), (15, 10))
        # 1.0 is the right/bottom edge: the last pixel.
        self.assertEqual(measure.pixel_of(1.0, 1.0, (60, 40)), (59, 39))
        # k / width stays on pixel k despite float rounding.
        for k in range(97):
            self.assertEqual(measure.pixel_of(k / 97, 0.0, (97, 1))[0], k)
        # Off-image canvas points clamp to the edges.
        self.assertEqual(measure.normalise_point(-5, 500, (10, 10)), (0.0, 1.0))

    def test_sample_normalised_matches_the_pixel_sample(self):
        image = ramp()
        self.assertEqual(
            measure.sample_normalised(image, 2.5 / 6, 3.5 / 5, 3),
            measure.sample(image, 2, 3, 3),
        )


class UnitTests(unittest.TestCase):
    def test_percent(self):
        self.assertEqual(measure.to_percent((255, 51, 0)), (100.0, 20.0, 0.0))

    def test_hsl_hand_computed(self):
        cases = {
            (255, 0, 0): (0.0, 100.0, 50.0),
            (0, 0, 255): (240.0, 100.0, 50.0),
            (255, 255, 255): (0.0, 0.0, 100.0),
            (0, 0, 0): (0.0, 0.0, 0.0),
            # max .8, min .2: L = 50 %, S = .6 / (1 - |2L - 1|) = 60 %,
            # hue between red and yellow: 60 * (G - B) / (max - min) = 30.
            (204, 127.5, 51): (30.0, 60.0, 50.0),
        }
        for rgb, expected in cases.items():
            with self.subTest(rgb=rgb):
                for got, want in zip(measure.to_hsl(rgb), expected):
                    self.assertAlmostEqual(got, want, places=6)

    def test_density_hand_computed(self):
        self.assertEqual(measure.density(255), 0.0)
        self.assertAlmostEqual(measure.density(25.5), 1.0, places=12)
        self.assertAlmostEqual(measure.density(2.55), 2.0, places=12)
        self.assertAlmostEqual(measure.density(127.5), math.log10(2), places=12)
        self.assertAlmostEqual(measure.DENSITY_MAX, 2.4065401804339554, places=12)

    def test_density_is_capped_below_one_level(self):
        for value in (0, 0.0, 0.25, 0.999, 1):
            with self.subTest(value=value):
                got = measure.density(value)
                self.assertTrue(math.isfinite(got))
                self.assertEqual(got, measure.DENSITY_MAX)
        self.assertEqual(
            measure.to_density((0, 255, 25.5))[:2], (measure.DENSITY_MAX, 0.0)
        )
        text = measure.format_reading((0, 255, 1), "density")
        self.assertEqual(text, "DR ≥2.41 DG 0.00 DB 2.41")
        self.assertNotIn("inf", text)
        self.assertNotIn("nan", text)

    def test_lab_matches_published_values_within_half_a_delta_e(self):
        for rgb, published in PUBLISHED_LAB_D50.items():
            with self.subTest(rgb=rgb):
                self.assertLess(delta_e(measure.to_lab(rgb), published), 0.5)

    def test_lab_is_relative_to_d50(self):
        self.assertEqual(measure.LAB_ILLUMINANT, "D50")
        for got, want in zip(measure.lab_white_point(), D50_WHITE):
            self.assertAlmostEqual(got, want, places=4)

    def test_lab_agrees_with_imagecms_up_to_its_8_bit_rounding(self):
        """ImageCms's own sRGB -> LAB transform (8-bit LAB) cross-check.

        8-bit LAB rounds L* to 100/255 and a*/b* to whole units, which
        alone allows about 0.73 ΔE; 1.0 leaves room for LittleCMS's own
        integer pipeline.
        """
        transform = ImageCms.buildTransform(
            ImageCms.createProfile("sRGB"), ImageCms.createProfile("LAB"), "RGB", "LAB"
        )
        values = (0, 1, 17, 64, 100, 128, 180, 230, 254, 255)
        patch = Image.new("RGB", (len(values) ** 3, 1))
        rgbs = [(r, g, b) for r in values for g in values for b in values]
        patch.putdata(rgbs)
        lab = ImageCms.applyTransform(patch, transform)
        for index, rgb in enumerate(rgbs):
            l8, a8, b8 = lab.getpixel((index, 0))
            cms = (l8 * 100.0 / 255.0, a8 - 128.0, b8 - 128.0)
            with self.subTest(rgb=rgb):
                self.assertLess(delta_e(measure.to_lab(rgb), cms), 1.0)

    def test_formatting(self):
        self.assertEqual(measure.format_reading((128, 64, 32), "rgb"), "R 128 G 64 B 32")
        self.assertEqual(
            measure.format_reading((128.5, 64, 32), "rgb"), "R 128.5 G 64.0 B 32.0"
        )
        self.assertEqual(
            measure.format_reading((255, 51, 0), "percent"), "R 100.0% G 20.0% B 0.0%"
        )
        self.assertEqual(measure.format_reading((255, 0, 0), "hsl"), "H 0° S 100% L 50%")
        self.assertEqual(
            measure.format_reading((128, 128, 128), "lab"), "L 53.6 a 0.0 b 0.0"
        )
        self.assertEqual(
            measure.format_reading((255, 25.5, 2.55), "density"),
            "DR 0.00 DG 1.00 DB 2.00",
        )
        self.assertEqual(set(measure.UNIT_LABELS), set(measure.UNITS))
        self.assertEqual(measure.UNIT_LABELS["lab"], "LAB (D50)")


class ValueErrorContractTests(unittest.TestCase):
    def test_bad_radius(self):
        for radius in (0, 2, 4, 7, -1, 3.5, True, "3", None, math.nan, math.inf):
            with self.subTest(radius=radius), self.assertRaises(ValueError):
                measure.sample(ramp(), 1, 1, radius)
        self.assertEqual(measure.check_radius(3.0), 3)

    def test_bad_points_and_images(self):
        image = ramp()
        for args in (
            (image, 6, 0),
            (image, 0, 5),
            (image, -0.1, 0),
            (image, math.nan, 0),
            (image, True, 0),
            (image, "1", 0),
            ("not an image", 0, 0),
            (None, 0, 0),
        ):
            with self.subTest(args=args[1:]), self.assertRaises(ValueError):
                measure.sample(*args)
        for u, v in ((1.01, 0), (0, -0.01), (math.inf, 0), (None, 0)):
            with self.subTest(u=u, v=v), self.assertRaises(ValueError):
                measure.sample_normalised(image, u, v)
        for size in ((0, 1), (1,), "ab", (1.5, 2), (True, 2)):
            with self.subTest(size=size), self.assertRaises(ValueError):
                measure.normalise_point(0, 0, size)

    def test_bad_values_and_units(self):
        for rgb in ((1, 2), (1, 2, 3, 4), (256, 0, 0), (-1, 0, 0), (math.nan, 0, 0),
                    (True, 0, 0), "abc", None):
            for function in (measure.to_percent, measure.to_hsl, measure.to_lab,
                             measure.to_density):
                with self.subTest(rgb=rgb, fn=function.__name__):
                    with self.assertRaises(ValueError):
                        function(rgb)
        for value in (-1, 256, math.nan, None, True):
            with self.subTest(value=value), self.assertRaises(ValueError):
                measure.density(value)
        for units in ("RGB", "", None, "xyz"):
            with self.subTest(units=units), self.assertRaises(ValueError):
                measure.format_reading((1, 2, 3), units)


class OpSchemaTests(unittest.TestCase):
    def test_validate_normalises_points(self):
        checked = ops.validate_op(
            {"op": "densitometer", "v": 1, "points": [(0, 1, 3.0), [0.5, 0.25, 5]]}
        )
        self.assertEqual(
            checked,
            {"op": "densitometer", "v": 1, "points": [[0.0, 1.0, 3], [0.5, 0.25, 5]]},
        )
        self.assertIsInstance(checked["points"][0][2], int)
        self.assertEqual(densitometer.validate({}), {"points": []})

    def test_registered_last_and_measurement_only(self):
        self.assertIs(ops.get("densitometer"), densitometer)
        self.assertEqual(ops.CANONICAL_ORDER[-1], "densitometer")
        self.assertTrue(ops.is_measurement_only("densitometer"))
        for op_id in ops.REGISTRY:
            if op_id != "densitometer":
                self.assertFalse(ops.is_measurement_only(op_id), op_id)

    def test_bad_params_raise_value_error(self):
        for params in (
            {"points": [[0.5, 0.5, 3]] * 9},
            {"points": [[0.5, 0.5]]},
            {"points": [[0.5, 0.5, 3, 1]]},
            {"points": [[1.5, 0.5, 3]]},
            {"points": [[0.5, -0.1, 3]]},
            {"points": [[0.5, 0.5, 2]]},
            {"points": [[0.5, 0.5, 3.5]]},
            {"points": [[0.5, 0.5, True]]},
            {"points": [{"x": 0.5}]},
            {"points": None},
            {"radius": 3},
            [],
        ):
            with self.subTest(params=params):
                with self.assertRaises(ValueError):
                    densitometer.validate(params)
                with self.assertRaises(ValueError):
                    densitometer.apply_pil(scene(), params)
        self.assertEqual(len(densitometer.validate({"points": [[0, 0, 1]] * 8})["points"]), 8)

    def test_identity_means_no_points(self):
        self.assertTrue(densitometer.is_identity({}))
        self.assertFalse(densitometer.is_identity({"points": POINTS}))

    def test_apply_pil_and_lut_never_change_a_value(self):
        for image in (scene(), scene().convert("L")):
            before = image.tobytes()
            out = densitometer.apply_pil(image, {"points": POINTS})
            self.assertIsNot(out, image)
            self.assertEqual(out.tobytes(), before)
            self.assertEqual(image.tobytes(), before)
        luts = densitometer.lut({"points": POINTS})
        self.assertEqual(luts, [[float(v) for v in range(256)]] * 3)

    def test_apply_pil_returns_rgb_for_other_modes_like_every_op(self):
        """The op contract (issue #209): an op at identity returns "L"/"RGB"
        as they are and any other mode as RGB, with or without points."""
        rgba = scene().convert("RGBA")
        rgba.putalpha(128)
        before = rgba.tobytes()
        for params in ({}, {"points": POINTS}):
            with self.subTest(params=params):
                out = densitometer.apply_pil(rgba, params)
                self.assertIsNot(out, rgba)
                self.assertEqual(out.mode, "RGB")
                self.assertEqual(out.tobytes(), rgba.convert("RGB").tobytes())
                self.assertEqual(rgba.tobytes(), before)


class NeverRendersTests(unittest.TestCase):
    def test_render_skips_the_op_and_reports_no_step(self):
        for base_ops in ([], [LEVELS], [LEVELS, SHARPEN], [SHARPEN]):
            with self.subTest(ops=[op["op"] for op in base_ops]):
                image = scene()
                before = image.tobytes()
                plain, plain_steps = render_module.render(image, Recipe(ops=base_ops))
                pinned, pinned_steps = render_module.render(
                    image, Recipe(ops=base_ops + [densitometer_op()])
                )
                self.assertEqual(pinned.tobytes(), plain.tobytes())
                self.assertEqual(pinned_steps, plain_steps)
                self.assertNotIn("densitometer", pinned_steps)
                self.assertEqual(image.tobytes(), before)

    def test_a_points_only_recipe_returns_the_input_itself(self):
        image = scene()
        out, steps = render_module.render(image, Recipe(ops=[densitometer_op()]))
        self.assertIs(out, image)
        self.assertEqual(steps, [])
        self.assertEqual(recipe.describe(Recipe(ops=[densitometer_op()])), "no adjustments")

    def test_the_op_never_breaks_a_lut_run(self):
        """levels + densitometer still fuses: the composed LUT runs once."""
        image = scene()
        with mock.patch.object(
            render_module, "_apply_lut_run", wraps=render_module._apply_lut_run
        ) as fused:
            render_module.render(
                image,
                Recipe(ops=[{"op": "neutral", "v": 1, "gains": [1.1, 1.0, 0.9]},
                            LEVELS, densitometer_op()]),
            )
        self.assertEqual(fused.call_count, 1)

    def test_apply_ops_and_step_labels_skip_the_op(self):
        image = scene()
        plain, plain_steps = ops.apply_ops(image, [LEVELS])
        pinned, pinned_steps = ops.apply_ops(image, [LEVELS, densitometer_op()])
        self.assertEqual(pinned.tobytes(), plain.tobytes())
        self.assertEqual(pinned_steps, plain_steps)
        self.assertEqual(ops.step_labels([LEVELS, densitometer_op()]), ["levels"])
        self.assertEqual(ops.step_labels([densitometer_op()]), [])

    def test_deep_render_carries_the_recipe_without_the_op(self):
        """16/48-bit: the op neither makes the deep path refuse nor alters LUTs."""
        self.assertEqual(
            render_module._fused_luts(Recipe(ops=[LEVELS, densitometer_op()])),
            render_module._fused_luts(Recipe(ops=[LEVELS])),
        )
        self.assertEqual(
            render_module._fused_luts(Recipe(ops=[densitometer_op()])),
            render_module._fused_luts(Recipe(ops=[])),
        )

    def test_render_file_at_every_depth(self):
        from studio import venv_worker

        scratch = make_scratch_dir()
        self.addCleanup(shutil.rmtree, scratch, True)
        source = scratch / "source.tiff"
        scene().save(source, format="TIFF")
        digest = sha256(source)

        plain = render_module.render_file(
            source, Recipe(ops=[LEVELS, SHARPEN]), scratch / "plain.tiff", depth="8"
        )
        pinned = render_module.render_file(
            source,
            Recipe(ops=[LEVELS, SHARPEN, densitometer_op()]),
            scratch / "pinned.tiff",
            depth="8",
        )
        self.assertTrue(pinned["success"], pinned["error"])
        self.assertEqual(pinned["steps"], plain["steps"])
        with Image.open(scratch / "plain.tiff") as a, Image.open(scratch / "pinned.tiff") as b:
            self.assertEqual(a.tobytes(), b.tobytes())

        sent = {}

        def fake_request(command, **payload):
            sent[payload["depth"]] = payload["luts"]
            return {"bits_per_sample": 16}

        for depth in ("16", "48"):
            with mock.patch.object(venv_worker, "request", side_effect=fake_request):
                result = render_module.render_file(
                    source,
                    Recipe(ops=[LEVELS, densitometer_op()]),
                    scratch / f"deep{depth}.tiff",
                    depth=depth,
                )
            with self.subTest(depth=depth):
                self.assertTrue(result["success"], result["error"])
                self.assertEqual(result["backend"], "venv")
                self.assertIsNone(result["error"])
                self.assertEqual(result["steps"], ["levels"])
        levels_luts = render_module._fused_luts(Recipe(ops=[LEVELS]))
        self.assertEqual(sent["48"], levels_luts)
        # A colour source at depth 16 sends all three tables and the worker
        # converts to grey afterwards (issue #156), so both depths match.
        self.assertEqual(sent["16"], levels_luts)
        self.assertEqual(sha256(source), digest)


class ProxyGridTests(unittest.TestCase):
    def test_before_and_after_share_the_preview_grid(self):
        """The view's "before" (proxy_image) is render_proxy's starting image."""
        large = scene((1500, 900))
        before = large.tobytes()
        proxy = render_module.proxy_image(large)
        self.assertEqual(proxy.size, (1200, 720))
        self.assertEqual(
            proxy.tobytes(), render_module.render_proxy(large, Recipe()).tobytes()
        )
        self.assertEqual(
            render_module.render_proxy(large, Recipe(ops=[LEVELS])).size, proxy.size
        )
        self.assertEqual(large.tobytes(), before)
        small = scene()
        self.assertIs(render_module.proxy_image(small), small)
        for bad in (None, "image"):
            with self.assertRaises(ValueError):
                render_module.proxy_image(bad)
        with self.assertRaises(ValueError):
            render_module.proxy_image(small, 0)


class ScanPathTests(unittest.TestCase):
    def test_the_exposure_path_never_holds_the_op(self):
        """The frozen golden scan path is untouched (tests/test_exposure_golden.py)."""
        exposure = {
            "levels": (10, 1.2, 240), "profile": "portra-400", "sharpen": 1.0,
            "grain": 3, "heal": True, "heal_sensitivity": 70,
            "wb_gains": (1.1, 1.0, 0.9),
        }
        built = recipe.exposure_to_recipe(exposure)
        self.assertNotIn("densitometer", [op["op"] for op in built.ops])
        self.assertNotIn("densitometer", jobs.adjustment_steps(exposure))


class ScanPathChoiceTests(unittest.TestCase):
    """Issue #299: measuring points never change how a scan is rendered."""

    EXPOSURE = {
        "levels": (12, 1.2, 240), "wb_gains": (1.1, 1.0, 0.9),
    }
    CURVES = {
        "op": "curves", "v": 1, "master": [[0, 0], [100, 140], [255, 255]],
    }

    def _scan(self, **extra):
        exposure = dict(self.EXPOSURE, **extra)
        return jobs.apply_exposure_adjustments(scene(), exposure)

    def test_points_scan_to_the_same_bytes_as_without_them(self):
        plain, plain_steps = self._scan()
        pinned, pinned_steps = self._scan(extra_ops=[densitometer_op()])
        self.assertEqual(pinned.tobytes(), plain.tobytes())
        self.assertEqual(pinned_steps, plain_steps)
        self.assertNotIn("densitometer", pinned_steps)

    def test_points_keep_the_op_by_op_path(self):
        with mock.patch.object(
            render_module, "render_recording", side_effect=AssertionError("whole")
        ):
            self._scan(extra_ops=[densitometer_op()])

    def test_the_points_are_still_saved_with_the_exposure_settings(self):
        exposure = dict(self.EXPOSURE, extra_ops=[densitometer_op()])
        saved = recipe.exposure_full_recipe(exposure)
        by_id = {op["op"]: op for op in saved.ops}
        self.assertEqual(by_id["densitometer"]["points"], POINTS)

    def test_a_pixel_changing_extra_op_still_renders_the_whole_recipe(self):
        for extra in ([self.CURVES], [self.CURVES, densitometer_op()]):
            with self.subTest(extra=[op["op"] for op in extra]):
                exposure = dict(self.EXPOSURE, extra_ops=extra)
                with mock.patch.object(
                    render_module, "render_recording",
                    wraps=render_module.render_recording,
                ) as spy:
                    got, steps = jobs.apply_exposure_adjustments(scene(), exposure)
                spy.assert_called_once()
                whole, whole_steps, _engines = render_module.render_recording(
                    scene(), recipe.exposure_full_recipe(exposure)
                )
                self.assertEqual(got.tobytes(), whole.tobytes())
                self.assertEqual(steps, whole_steps)
                self.assertIn("curves", steps)

    def test_an_invalid_extra_op_still_raises(self):
        for bad in (
            {"op": "no_such_op", "v": 1},
            {"op": "densitometer", "v": 1, "points": "nope"},
            {"op": "curves", "v": 1, "master": [[5, 5], [255, 255]]},
            "not a dict",
        ):
            with self.subTest(bad=bad):
                exposure = dict(self.EXPOSURE, extra_ops=[bad, densitometer_op()])
                with self.assertRaises(ValueError) as caught:
                    jobs.apply_exposure_adjustments(scene(), exposure)
                with self.assertRaises(ValueError) as expected:
                    recipe.exposure_full_recipe(exposure)
                self.assertEqual(str(caught.exception), str(expected.exception))


class FileSpecificTests(unittest.TestCase):
    def _recipe(self):
        return Recipe(ops=[LEVELS, densitometer_op()])

    def test_points_never_travel_with_copy_paste_or_presets(self):
        self.assertIn("densitometer", recipe_edit.NON_TRANSFERABLE_OPS)
        self.assertEqual(
            [op["op"] for op in recipe_edit.pick_ops(self._recipe())], ["levels"]
        )
        self.assertEqual(recipe_edit.pick_ops(self._recipe(), ["densitometer"]), [])

    def test_a_whole_paste_keeps_the_targets_own_points(self):
        clipboard = recipe_edit.RecipeClipboard()
        clipboard.copy(Recipe(ops=[SHARPEN, densitometer_op([[0.1, 0.1, 1]])]))
        pasted = clipboard.paste_onto(self._recipe())
        by_id = {op["op"]: op for op in pasted.ops}
        self.assertEqual(sorted(by_id), ["densitometer", "sharpen"])
        self.assertEqual(by_id["densitometer"]["points"], densitometer_op()["points"])


class SaveReloadTests(unittest.TestCase):
    """Acceptance: pinned points survive a save and reload."""

    def setUp(self):
        self.scratch = make_scratch_dir()
        self.addCleanup(shutil.rmtree, self.scratch, True)
        self.source = self.scratch / "frame.tiff"
        scene().save(self.source, format="TIFF")
        self.digest = sha256(self.source)

    def tearDown(self):
        self.assertEqual(sha256(self.source), self.digest, "the original changed")

    def test_json_round_trip(self):
        built = Recipe(ops=[LEVELS, densitometer_op()])
        again = Recipe.from_dict(json.loads(json.dumps(built.to_dict())))
        self.assertEqual(again, built)

    def test_save_edit_and_reopen_keep_the_points(self):
        built = Recipe(ops=[LEVELS, densitometer_op()])
        result = edit_io.save_edit(self.source, built)
        self.assertTrue(result["ok"], result["message"])
        loaded = recipe.load_sidecar(self.source)
        self.assertEqual(loaded["status"], "loaded")
        reopened, note = edit_io.open_for_edit(self.source)
        self.assertIsNone(note)
        for got in (loaded["recipe"], reopened):
            by_id = {op["op"]: op for op in got.ops}
            self.assertEqual(by_id["densitometer"]["points"], POINTS)
        # The edited copy renders exactly as without the points.
        with Image.open(result["render"]) as saved:
            expected, _steps = render_module.render(scene(), Recipe(ops=[LEVELS]))
            self.assertEqual(saved.convert("RGB").tobytes(), expected.tobytes())


if __name__ == "__main__":
    unittest.main()
