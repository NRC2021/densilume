"""Issue #96 (PAR-41): the ``retouch`` edit op — clone and heal strokes.

Headless and scanner-free. Covers:

- replay: the same recipe renders byte-identical bytes twice, and two
  ``render_file`` runs write identical files;
- pixel scoping: a pixel where the stroke mask is 0 is copied
  unchanged, for clone and for heal;
- originals: the source file's bytes are byte-compared before and
  after every render;
- validation: bad strokes raise ValueError (empty points, out-of-range
  radius, ``offset`` on heal, more than 500 strokes, more than 2000
  points, and the rest of the contract);
- decision D2: a proxy render and a full render agree on the stroke's
  location (the centre pixel is healed in both) — the regression test
  for normalised stroke geometry;
- ``stroke_mask`` and ``adjust.ring_median_fill``, the shared heal
  fill (decision D3).

Run from the repo root:

    python3 -m unittest tests.test_retouch -v
"""

import copy
import hashlib
import json
import math
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

from PIL import Image

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import studio.ops as ops
import studio.recipe as recipe
import studio.render as render_module
from studio import adjust

_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None

RETOUCH = ops.get("retouch")

BACKGROUND = (120, 110, 100)
DEFECT = (250, 250, 250)


def make_scratch_dir():
    """A private throwaway directory for one test."""
    return Path(tempfile.mkdtemp(prefix="pn-retouch-tests-", dir=_SCRATCH_BASE)).resolve()


def flat_rgb(size=(64, 64), color=BACKGROUND):
    return Image.new("RGB", size, color)


def heal_stroke(x=0.5, y=0.5, radius=0.1, hardness=1.0):
    return {"mode": "heal", "points": [[x, y]], "radius": radius, "hardness": hardness}


def clone_stroke(x=0.5, y=0.5, radius=0.1, hardness=1.0, offset=(-0.25, 0.0)):
    return {
        "mode": "clone",
        "points": [[x, y]],
        "radius": radius,
        "hardness": hardness,
        "offset": list(offset),
    }


def paint_speck(img, x, y, w, h, color):
    px = img.load()
    for yy in range(y, y + h):
        for xx in range(x, x + w):
            if 0 <= xx < img.size[0] and 0 <= yy < img.size[1]:
                px[xx, yy] = color


def defective(size=(64, 64), specks=((20, 20, 5, 5),)):
    """Flat background with bright defect specks at pixel positions."""
    img = flat_rgb(size)
    for x, y, w, h in specks:
        paint_speck(img, x, y, w, h, DEFECT)
    return img


def mask_image(size, stroke):
    return RETOUCH.stroke_mask(size, stroke)


def assert_outside_mask_unchanged(testcase, before, after, mask, label=""):
    """Pixels where ``mask`` is 0 must be byte-identical to the input."""
    bp, ap, mp = before.load(), after.load(), mask.load()
    w, h = before.size
    for y in range(h):
        for x in range(w):
            if not mp[x, y]:
                testcase.assertEqual(ap[x, y], bp[x, y], f"{label} pixel {(x, y)}")


class StrokeMaskTests(unittest.TestCase):
    def test_returns_new_l_mask_of_the_canvas_size(self):
        mask = mask_image((80, 50), heal_stroke())
        self.assertIsInstance(mask, Image.Image)
        self.assertEqual(mask.mode, "L")
        self.assertEqual(mask.size, (80, 50))

    def test_single_point_stroke_is_a_disc_around_the_point(self):
        mask = mask_image((101, 101), heal_stroke(x=0.5, y=0.5, radius=0.1))
        self.assertEqual(mask.getpixel((50, 50)), 255)
        self.assertEqual(mask.getpixel((60, 50)), 255)
        self.assertEqual(mask.getpixel((50, 80)), 0)
        self.assertEqual(mask.getpixel((0, 0)), 0)

    def test_hardness_one_gives_a_binary_mask(self):
        mask = mask_image((64, 64), heal_stroke(hardness=1.0))
        self.assertEqual(set(mask.tobytes()) - {0, 255}, set())

    def test_low_hardness_feathers_the_stamp(self):
        hard = mask_image((64, 64), heal_stroke(radius=0.2, hardness=1.0))
        soft = mask_image((64, 64), heal_stroke(radius=0.2, hardness=0.0))
        self.assertNotEqual(set(soft.tobytes()) - {0, 255}, set())
        self.assertGreater(hard.histogram()[255], soft.histogram()[255])
        feathered = soft.getpixel((32 + 5, 32))
        self.assertGreater(feathered, 0)
        self.assertLess(feathered, 255)

    def test_stamps_are_stamped_along_the_polyline(self):
        line = {
            "mode": "heal",
            "points": [[0.2, 0.5], [0.8, 0.5]],
            "radius": 0.05,
            "hardness": 1.0,
        }
        mask = mask_image((101, 101), line)
        self.assertGreater(mask.getpixel((20, 50)), 0)
        self.assertGreater(mask.getpixel((50, 50)), 0)
        self.assertGreater(mask.getpixel((80, 50)), 0)
        self.assertEqual(mask.getpixel((50, 20)), 0)

    def test_radius_is_a_fraction_of_the_long_edge(self):
        wide = mask_image((200, 100), heal_stroke(radius=0.1))
        self.assertGreater(wide.getpixel((100, 50)), 0)
        self.assertEqual(wide.getpixel((125, 50)), 0)
        self.assertEqual(wide.getpixel((100, 75)), 0)

    def test_deterministic_across_calls(self):
        stroke = heal_stroke(x=0.3, y=0.7, radius=0.07, hardness=0.4)
        first = mask_image((90, 70), stroke).tobytes()
        second = mask_image((90, 70), stroke).tobytes()
        self.assertEqual(first, second)

    def test_bad_input_raises_value_error(self):
        for size in ((0, 10), (10, 0), (10,), "64x64", (True, 10), (10, 2.5), None):
            with self.subTest(size=size), self.assertRaises(ValueError):
                RETOUCH.stroke_mask(size, heal_stroke())
        for stroke in (None, {}, {"mode": "heal"}):
            with self.subTest(stroke=stroke), self.assertRaises(ValueError):
                RETOUCH.stroke_mask((10, 10), stroke)


class ApplyPilTests(unittest.TestCase):
    def test_identity_strokes_return_a_new_equal_image(self):
        for image in (flat_rgb(), flat_rgb().convert("L")):
            out = RETOUCH.apply_pil(image, {})
            self.assertIsNot(out, image)
            self.assertEqual(out.mode, image.mode)
            self.assertEqual(out.tobytes(), image.tobytes())

    def test_is_identity_only_without_strokes(self):
        self.assertTrue(RETOUCH.is_identity({}))
        self.assertTrue(RETOUCH.is_identity({"strokes": []}))
        self.assertFalse(RETOUCH.is_identity({"strokes": [heal_stroke()]}))
        self.assertFalse(RETOUCH.is_identity({"strokes": [clone_stroke()]}))

    def test_heal_replaces_the_speck_with_the_background(self):
        img = defective()
        out = RETOUCH.apply_pil(img, {"strokes": [heal_stroke(x=20 / 63, y=20 / 63)]})
        self.assertEqual(out.getpixel((20, 20)), BACKGROUND)
        self.assertEqual(out.getpixel((22, 22)), BACKGROUND)

    def test_pixels_outside_the_mask_are_unchanged_heal(self):
        img = defective()
        stroke = heal_stroke(x=20 / 63, y=20 / 63, radius=0.1, hardness=0.5)
        mask = mask_image(img.size, stroke)
        before = img.copy()
        out = RETOUCH.apply_pil(img, {"strokes": [stroke]})
        assert_outside_mask_unchanged(self, before, out, mask, "heal")

    def test_pixels_outside_the_mask_are_unchanged_clone(self):
        img = defective()
        stroke = clone_stroke(x=20 / 63, y=20 / 63, radius=0.1, hardness=0.5)
        mask = mask_image(img.size, stroke)
        before = img.copy()
        out = RETOUCH.apply_pil(img, {"strokes": [stroke]})
        assert_outside_mask_unchanged(self, before, out, mask, "clone")

    def test_clone_copies_from_the_offset_region(self):
        img = Image.new("RGB", (64, 64), (10, 10, 200))
        paint_speck(img, 0, 0, 32, 64, (200, 10, 10))
        stroke = {
            "mode": "clone",
            "points": [[0.5, 0.5]],
            "radius": 0.1,
            "hardness": 1.0,
            "offset": [-0.4, 0.0],
        }
        out = RETOUCH.apply_pil(img, {"strokes": [stroke]})
        self.assertEqual(out.getpixel((32, 32)), (200, 10, 10))
        self.assertEqual(img.getpixel((32, 32)), (10, 10, 200))

    def test_clone_with_zero_offset_is_a_no_op_through_the_mask(self):
        img = defective()
        stroke = clone_stroke(offset=(0.0, 0.0))
        out = RETOUCH.apply_pil(img, {"strokes": [stroke]})
        self.assertEqual(out.tobytes(), img.tobytes())

    def test_heal_fill_is_the_ring_median(self):
        img = flat_rgb((80, 80), (60, 120, 180))
        paint_speck(img, 30, 30, 6, 6, DEFECT)
        stroke = heal_stroke(x=0.5, y=0.5, radius=0.15, hardness=1.0)
        out = RETOUCH.apply_pil(img, {"strokes": [stroke]})
        radius_px = 0.15 * 80
        extent = math.ceil(radius_px)
        x0 = int(round(0.5 * 79)) - extent
        y0 = int(round(0.5 * 79)) - extent
        x1 = int(round(0.5 * 79)) + extent + 1
        y1 = int(round(0.5 * 79)) + extent + 1
        reds, greens, blues = [], [], []
        px = img.load()
        for y in range(y0 - 2, y1 + 2):
            for x in range(x0 - 2, x1 + 2):
                if not (0 <= x < 80 and 0 <= y < 80):
                    continue
                if x0 <= x < x1 and y0 <= y < y1:
                    continue
                r, g, b = px[x, y]
                reds.append(r)
                greens.append(g)
                blues.append(b)

        def median(values):
            values.sort()
            return values[len(values) // 2]

        expected = (median(reds), median(greens), median(blues))
        self.assertEqual(out.getpixel((33, 33)), expected)

    def test_strokes_apply_in_order(self):
        img = Image.new("RGB", (64, 64), (0, 200, 0))
        paint_speck(img, 0, 0, 21, 64, (200, 0, 0))
        paint_speck(img, 43, 0, 21, 64, (0, 0, 200))
        left = {
            "mode": "clone",
            "points": [[0.5, 0.5]],
            "radius": 0.1,
            "hardness": 1.0,
            "offset": [-0.34, 0.0],
        }
        right = {
            "mode": "clone",
            "points": [[0.5, 0.5]],
            "radius": 0.1,
            "hardness": 1.0,
            "offset": [0.34, 0.0],
        }
        in_order = RETOUCH.apply_pil(img, {"strokes": [left, right]})
        reversed_order = RETOUCH.apply_pil(img, {"strokes": [right, left]})
        self.assertEqual(in_order.getpixel((32, 32)), (0, 0, 200))
        self.assertEqual(reversed_order.getpixel((32, 32)), (200, 0, 0))

    def test_inputs_are_never_modified(self):
        for image in (flat_rgb(), flat_rgb().convert("L")):
            for params in ({"strokes": [heal_stroke()]}, {"strokes": [clone_stroke()]}):
                before = image.tobytes()
                params_before = copy.deepcopy(params)
                RETOUCH.apply_pil(image, params)
                self.assertEqual(image.tobytes(), before)
                self.assertEqual(params, params_before)

    def test_works_on_l_images(self):
        img = Image.new("L", (64, 64), 90)
        paint_speck(img, 20, 20, 5, 5, 255)
        out = RETOUCH.apply_pil(img, {"strokes": [heal_stroke(x=20 / 63, y=20 / 63)]})
        self.assertEqual(out.mode, "L")
        self.assertEqual(out.getpixel((22, 22)), 90)


class ValidationTests(unittest.TestCase):
    def test_normalised_form_is_stable(self):
        params = {"strokes": [heal_stroke(), clone_stroke()]}
        once = RETOUCH.validate(params)
        twice = RETOUCH.validate(once)
        self.assertEqual(once, twice)
        self.assertIsInstance(once["strokes"][0]["radius"], float)
        self.assertNotIn("offset", once["strokes"][0])
        self.assertEqual(once["strokes"][1]["offset"], [-0.25, 0.0])

    def test_validate_never_mutates_its_input(self):
        params = {"strokes": [clone_stroke()]}
        before = copy.deepcopy(params)
        RETOUCH.validate(params)
        self.assertEqual(params, before)

    def test_rejects_bad_strokes(self):
        many_points = [
            {"mode": "heal", "points": [[0.5, 0.5]] * 2001, "radius": 0.1, "hardness": 1.0}
        ]
        cases = {
            "empty points": [
                {"mode": "heal", "points": [], "radius": 0.1, "hardness": 1.0}
            ],
            "radius 0": [{"mode": "heal", "points": [[0.5, 0.5]], "radius": 0.0, "hardness": 1.0}],
            "radius negative": [
                {"mode": "heal", "points": [[0.5, 0.5]], "radius": -0.1, "hardness": 1.0}
            ],
            "radius over max": [
                {"mode": "heal", "points": [[0.5, 0.5]], "radius": 0.25001, "hardness": 1.0}
            ],
            "radius not a number": [
                {"mode": "heal", "points": [[0.5, 0.5]], "radius": "big", "hardness": 1.0}
            ],
            "radius nan": [
                {"mode": "heal", "points": [[0.5, 0.5]], "radius": math.nan, "hardness": 1.0}
            ],
            "offset on heal": [
                {
                    "mode": "heal",
                    "points": [[0.5, 0.5]],
                    "radius": 0.1,
                    "hardness": 1.0,
                    "offset": [0.1, 0.1],
                }
            ],
            "missing offset on clone": [
                {"mode": "clone", "points": [[0.5, 0.5]], "radius": 0.1, "hardness": 1.0}
            ],
            "offset out of range": [
                clone_stroke(offset=(1.5, 0.0)),
            ],
            "offset wrong length": [
                clone_stroke(offset=(0.1,)),
            ],
            "more than 500 strokes": [heal_stroke() for _ in range(501)],
            "more than 2000 points": many_points,
            "point out of range": [
                {"mode": "heal", "points": [[1.5, 0.5]], "radius": 0.1, "hardness": 1.0}
            ],
            "point wrong length": [
                {"mode": "heal", "points": [[0.5]], "radius": 0.1, "hardness": 1.0}
            ],
            "point not a number": [
                {"mode": "heal", "points": [["a", 0.5]], "radius": 0.1, "hardness": 1.0}
            ],
            "hardness out of range": [
                heal_stroke(hardness=1.5),
            ],
            "hardness negative": [
                heal_stroke(hardness=-0.1),
            ],
            "mode unknown": [
                {"mode": "smear", "points": [[0.5, 0.5]], "radius": 0.1, "hardness": 1.0}
            ],
            "mode missing": [{"points": [[0.5, 0.5]], "radius": 0.1, "hardness": 1.0}],
            "stroke not a dict": ["heal"],
            "unknown stroke key": [dict(heal_stroke(), feather=2)],
            "points not a list": [
                {"mode": "heal", "points": 5, "radius": 0.1, "hardness": 1.0}
            ],
        }
        for label, strokes in cases.items():
            with self.subTest(case=label):
                with self.assertRaises(ValueError):
                    RETOUCH.validate({"strokes": strokes})
                with self.assertRaises(ValueError):
                    RETOUCH.is_identity({"strokes": strokes})
                with self.assertRaises(ValueError):
                    RETOUCH.apply_pil(flat_rgb(), {"strokes": strokes})

    def test_rejects_bad_params(self):
        for params in (None, [], "strokes", {"bogus": 1}, {"strokes": 5}, {"strokes": None}):
            with self.subTest(params=params), self.assertRaises(ValueError):
                RETOUCH.validate(params)

    def test_accepts_the_contract_boundaries(self):
        ok = {
            "strokes": [
                {
                    "mode": "clone",
                    "points": [[0.0, 1.0]],
                    "radius": 0.25,
                    "hardness": 0.0,
                    "offset": [-1.0, 1.0],
                },
                {
                    "mode": "heal",
                    "points": [[0.0, 0.0]] * 2000,
                    "radius": RETOUCH.MIN_RADIUS,
                    "hardness": 1.0,
                },
            ]
        }
        RETOUCH.validate(ok)
        RETOUCH.validate({"strokes": [heal_stroke() for _ in range(500)]})


class ReplayTests(unittest.TestCase):
    def _scene(self):
        img = defective(specks=((10, 10, 4, 4), (40, 30, 3, 6), (50, 50, 2, 2)))
        paint_speck(img, 0, 0, 20, 64, (30, 30, 30))
        return img

    def _recipe(self):
        return recipe.Recipe(
            ops=[
                {
                    "op": "retouch",
                    "v": 1,
                    "strokes": [
                        heal_stroke(x=10 / 63, y=10 / 63, radius=0.08, hardness=0.8),
                        heal_stroke(x=41 / 63, y=33 / 63, radius=0.05, hardness=1.0),
                        clone_stroke(x=51 / 63, y=51 / 63, radius=0.06, offset=(-0.2, 0.1)),
                    ],
                }
            ]
        )

    def test_replaying_the_same_recipe_gives_identical_bytes(self):
        image = self._scene()
        built = self._recipe()
        first, steps1 = render_module.render(image, built)
        second, steps2 = render_module.render(image, built)
        self.assertEqual(steps1, ["retouch"])
        self.assertEqual(steps1, steps2)
        self.assertEqual(first.tobytes(), second.tobytes())

    def test_render_file_output_is_identical_across_two_runs(self):
        scratch = make_scratch_dir()
        self.addCleanup(shutil.rmtree, scratch, True)
        source = scratch / "source.tiff"
        self._scene().save(source, format="TIFF")
        built = self._recipe()
        first = scratch / "out1.tiff"
        second = scratch / "out2.tiff"
        result1 = render_module.render_file(source, built, first, depth="8")
        result2 = render_module.render_file(source, built, second, depth="8")
        self.assertTrue(result1["success"], result1["error"])
        self.assertTrue(result2["success"], result2["error"])
        self.assertEqual(result1["steps"], ["retouch"])
        self.assertEqual(first.read_bytes(), second.read_bytes())

    def test_source_file_bytes_are_unchanged_after_a_render(self):
        scratch = make_scratch_dir()
        self.addCleanup(shutil.rmtree, scratch, True)
        source = scratch / "source.tiff"
        self._scene().save(source, format="TIFF")
        before = hashlib.sha256(source.read_bytes()).hexdigest()
        result = render_module.render_file(
            source, self._recipe(), scratch / "out.tiff", depth="8"
        )
        self.assertTrue(result["success"], result["error"])
        self.assertTrue(result["input_unchanged"])
        self.assertEqual(hashlib.sha256(source.read_bytes()).hexdigest(), before)

    def test_the_recipe_round_trips_through_json(self):
        built = self._recipe()
        data = built.to_dict()
        again = recipe.Recipe.from_dict(json.loads(json.dumps(data)))
        self.assertEqual(again.to_dict(), data)
        self.assertEqual(again, built)

    def test_deep_render_refuses_the_op_honestly(self):
        with self.assertRaises(ValueError) as caught:
            render_module._fused_luts(self._recipe())
        self.assertIn("depth '8'", str(caught.exception))


class ProxyVsFullTests(unittest.TestCase):
    """Decision D2: strokes are normalised, so proxy and full agree.

    The regression test: ``render_proxy`` shrinks to 1200 px BEFORE the
    ops run, so a pixel-space stroke would land in the wrong place at
    the wrong resolution. Sample the centre pixel in both renders.
    """

    WIDTH = 2400
    HEIGHT = 1600
    A = (0.3, 0.4)   # the stroke's target
    B = (0.75, 0.75)  # a defect far outside the stroke

    def _scene(self):
        img = flat_rgb((self.WIDTH, self.HEIGHT))
        for x, y in (self.A, self.B):
            cx = int(round(x * (self.WIDTH - 1)))
            cy = int(round(y * (self.HEIGHT - 1)))
            paint_speck(img, cx - 12, cy - 12, 24, 24, DEFECT)
        return img

    def _recipe(self, mode):
        if mode == "heal":
            stroke = heal_stroke(x=self.A[0], y=self.A[1], radius=0.05, hardness=1.0)
        else:
            stroke = clone_stroke(
                x=self.A[0], y=self.A[1], radius=0.05, hardness=1.0, offset=(-0.2, -0.2)
            )
        return recipe.Recipe(ops=[{"op": "retouch", "v": 1, "strokes": [stroke]}])

    def _sample(self, image, x, y):
        return image.getpixel(
            (int(round(x * (image.size[0] - 1))), int(round(y * (image.size[1] - 1))))
        )

    def _render_pair(self, mode):
        image = self._scene()
        built = self._recipe(mode)
        full, _steps = render_module.render(image, built)
        proxy = render_module.render_proxy(image, built, max_edge=1200)
        self.assertEqual(full.size, (self.WIDTH, self.HEIGHT))
        self.assertEqual(proxy.size, (1200, 800))
        return full, proxy

    def test_proxy_and_full_agree_on_the_strokes_location_heal(self):
        full, proxy = self._render_pair("heal")
        for label, rendered in (("full", full), ("proxy", proxy)):
            with self.subTest(render=label):
                self.assertEqual(self._sample(rendered, *self.A), BACKGROUND)
                self.assertEqual(self._sample(rendered, *self.B), DEFECT)

    def test_proxy_and_full_agree_on_the_strokes_location_clone(self):
        full, proxy = self._render_pair("clone")
        for label, rendered in (("full", full), ("proxy", proxy)):
            with self.subTest(render=label):
                self.assertEqual(self._sample(rendered, *self.A), BACKGROUND)
                self.assertEqual(self._sample(rendered, *self.B), DEFECT)


class RingMedianFillTests(unittest.TestCase):
    def test_fills_only_the_masked_pixels(self):
        img = flat_rgb((40, 40), (10, 20, 30))
        mask = Image.new("L", (40, 40), 0)
        mask.paste(255, (10, 10, 20, 20))
        paint_speck(img, 12, 12, 3, 3, DEFECT)
        before = img.copy()
        out = adjust.ring_median_fill(img, mask)
        self.assertIsNot(out, img)
        self.assertEqual(img.tobytes(), before.tobytes())
        bp, op = before.load(), out.load()
        for y in range(40):
            for x in range(40):
                if 10 <= x < 20 and 10 <= y < 20:
                    self.assertEqual(op[x, y], (10, 20, 30), (x, y))
                else:
                    self.assertEqual(op[x, y], bp[x, y], (x, y))

    def test_zero_mask_copies_unchanged(self):
        img = defective()
        out = adjust.ring_median_fill(img, Image.new("L", img.size, 0))
        self.assertEqual(out.tobytes(), img.tobytes())

    def test_bad_input_raises_value_error(self):
        img = flat_rgb()
        for image, mask in (
            (None, Image.new("L", (64, 64), 255)),
            (img, None),
            (img, Image.new("RGB", (64, 64), 255)),
            (img, Image.new("L", (32, 32), 255)),
        ):
            with self.subTest(mask=mask), self.assertRaises(ValueError):
                adjust.ring_median_fill(image, mask)

    def test_deterministic_and_input_untouched(self):
        img = defective()
        mask = mask_image(img.size, heal_stroke(x=20 / 63, y=20 / 63))
        before = img.tobytes()
        first = adjust.ring_median_fill(img, mask)
        second = adjust.ring_median_fill(img, mask)
        self.assertEqual(first.tobytes(), second.tobytes())
        self.assertEqual(img.tobytes(), before)


if __name__ == "__main__":
    unittest.main()
