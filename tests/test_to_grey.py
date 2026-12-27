"""Issue #84 (PAR-17): colour to grey -- the op and its panel tool.

Layers (scanner never involved; GUI classes use the display canary):

1. ``ToGreyOpTests`` (headless) -- registry and schema, the ValueError
   contract naming ``to_grey.<param>``, the "never identity" rule, the
   three acceptance criteria (the output is neutral, R = G = B, for
   every preset and for random weights; raising the red weight
   brightens only the red patches, every other patch byte-identical;
   the preset table, pinned exactly), the neutral preset against
   Pillow's ``convert("L")``, the formula against a pure-Python oracle
   built on selective colour's public weighting, the lift toward each
   pixel's own brightest channel (shading inside reds survives the red
   filter; three pinned values), the darkening toward each pixel's own
   darkest channel (a pale sky stays light, pinned under the yellow,
   orange and red filters; fully saturated colours pinned at the
   values darkening toward black gave; every grey stays between its
   pixel's darkest and brightest channels), dark-to-bright ramps of
   every primary and secondary colour, pure and pale, staying
   monotonic under every preset, neutral pixels never changing under
   every preset and output, ``"L"`` output and ``"L"`` input, and
   inputs (pixels in memory and a TIFF on disk) untouched.

   ``RowStripTests`` (headless, issue #351) -- the conversion runs in
   strips of rows (``_rows``): strip output is byte-identical to
   whole-image output on an image taller than two strips with a ragged
   last strip, for every preset, custom weights and both outputs; the
   float planes are only ever built one strip at a time; an image one
   strip tall runs in one piece; the input is untouched.

2. ``RenderIntegrationTests`` (headless) -- ``studio.render.render``
   runs the op between LUT runs and matches sequential ``apply_pil``;
   a 16/48-bit render refuses the op BY NAME and ``render_file`` falls
   back to 8-bit honestly, leaving the source file byte-identical.

3. ``ToGreyToolTests`` (display canary) -- the panel tool: off by
   default, the switch puts the op in the recipe even at all-zero
   weights, one "changed" per action (a preset choice moves six rows
   and emits once), the preset dropdown follows the rows, a recipe
   round trip through the AdjustmentPanel never emits, and the
   grey-file lock.

Issue: https://github.com/NRC2021/densilume/issues/84

Run from the repo root:

    python3 -m unittest tests.test_to_grey -v
"""

import colorsys
import hashlib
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

import studio.ops as ops  # noqa: E402
import studio.render as render_module  # noqa: E402
from studio.ops import selective_color as sc  # noqa: E402
from studio.ops import to_grey  # noqa: E402
from studio.recipe import Recipe  # noqa: E402

_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None


def make_scratch_dir():
    return Path(
        tempfile.mkdtemp(prefix="pn-to-grey-tests-", dir=_SCRATCH_BASE)
    ).resolve()


def pixels(image):
    """Every pixel of ``image`` as a list (Pillow 10..13 compatible)."""
    width, height = image.size
    return [image.getpixel((x, y)) for y in range(height) for x in range(width)]


#: The patch fixture: name -> colour. "red" and "dark_red" are the red
#: patches; every other patch is at least 60 degrees from red, or grey.
PATCHES = (
    ("red", (255, 0, 0)),
    ("dark_red", (150, 10, 10)),
    ("yellow", (255, 255, 0)),
    ("green", (0, 255, 0)),
    ("cyan", (0, 255, 255)),
    ("blue", (0, 0, 255)),
    ("magenta", (255, 0, 255)),
    ("white", (255, 255, 255)),
    ("grey", (128, 128, 128)),
    ("black", (0, 0, 0)),
)
RED_PATCHES = {"red", "dark_red"}

#: Each patch is a 4x4 block, so the fixture is 40x4.
PATCH = 4


def patch_image():
    image = Image.new("RGB", (PATCH * len(PATCHES), PATCH))
    for index, (_, colour) in enumerate(PATCHES):
        image.paste(colour, (index * PATCH, 0, (index + 1) * PATCH, PATCH))
    return image


def patch_values(image):
    """name -> the grey value of each patch's top-left pixel."""
    grey = image if image.mode == "L" else image.split()[0]
    return {
        name: grey.getpixel((index * PATCH, 0)) for index, (name, _) in enumerate(PATCHES)
    }


def patch_bytes(image, index):
    return image.crop((index * PATCH, 0, (index + 1) * PATCH, PATCH)).tobytes()


def hue_wheel(steps=180):
    """One column per hue; rows of full, pastel, muted and near-grey colour."""
    rows = ((1.0, 1.0), (0.6, 1.0), (1.0, 0.5), (0.3, 0.8), (0.05, 0.9), (0.15, 0.4))
    image = Image.new("RGB", (steps, len(rows)))
    data = []
    for saturation, value in rows:
        for x in range(steps):
            r, g, b = colorsys.hsv_to_rgb(x / steps, saturation, value)
            data.append(tuple(int(round(c * 255)) for c in (r, g, b)))
    image.putdata(data)
    return image


def grey_ramp():
    image = Image.new("RGB", (256, 1))
    image.putdata([(v, v, v) for v in range(256)])
    return image


def random_rgb(size=(64, 48), seed=84):
    rng = random.Random(seed)
    image = Image.new("RGB", size)
    image.putdata(
        [
            (rng.randrange(256), rng.randrange(256), rng.randrange(256))
            for _ in range(size[0] * size[1])
        ]
    )
    return image


def random_weights(seed):
    rng = random.Random(seed)
    return {name: round(rng.uniform(-1.0, 1.0), 3) for name in to_grey.RANGES}


def oracle(rgb, params):
    """The module docstring's grey value for one pixel, in pure Python."""
    p = to_grey.validate(params)
    r, g, b = rgb
    y = 0.299 * r + 0.587 * g + 0.114 * b
    amount = sum(
        p[name] * sc.pixel_weight(rgb, center, sc.DEFAULT_WIDTH)
        for name, center in to_grey.CENTERS
    )
    amount = min(1.0, max(-1.0, amount))
    if amount > 0:
        y = y + amount * (max(rgb) - y)
    else:
        y = y + amount * (y - min(rgb))
    return min(255, max(0, int(y + 0.5)))


class ToGreyOpTests(unittest.TestCase):
    def test_registered_in_its_canonical_slot_without_a_lut(self):
        self.assertIs(ops.get("to_grey"), to_grey)
        self.assertEqual(to_grey.VERSION, 1)
        self.assertEqual(to_grey.LABEL, "colour to grey")
        order = ops.CANONICAL_ORDER
        self.assertEqual(order.index("to_grey"), order.index("selective_color") + 1)
        self.assertFalse(hasattr(to_grey, "lut"))

    def test_schema(self):
        self.assertEqual(
            [param.name for param in to_grey.PARAMS],
            ["red", "yellow", "green", "cyan", "blue", "magenta", "output"],
        )
        self.assertEqual(
            to_grey.validate({}),
            {
                "red": 0.0, "yellow": 0.0, "green": 0.0, "cyan": 0.0,
                "blue": 0.0, "magenta": 0.0, "output": "rgb",
            },
        )
        self.assertEqual(to_grey.OUTPUTS, ("rgb", "l"))
        # The ranges and centres are selective colour's own.
        self.assertIs(to_grey.CENTERS, sc.FIXED_CENTERS)

    def test_value_error_names_the_parameter(self):
        cases = [
            ({"red": 1.5}, "to_grey.red"),
            ({"blue": -1.01}, "to_grey.blue"),
            ({"green": True}, "to_grey.green"),
            ({"cyan": "0.2"}, "to_grey.cyan"),
            ({"magenta": float("nan")}, "to_grey.magenta"),
            ({"output": "RGB"}, "to_grey.output"),
            ({"output": None}, "to_grey.output"),
        ]
        for params, name in cases:
            with self.subTest(params=params):
                for call in (to_grey.validate, to_grey.is_identity):
                    with self.assertRaises(ValueError) as caught:
                        call(params)
                    self.assertIn(name, str(caught.exception))
                with self.assertRaises(ValueError):
                    to_grey.apply_pil(patch_image(), params)
        with self.assertRaises(ValueError) as caught:
            to_grey.validate({"orange": 0.1})
        self.assertIn("orange", str(caught.exception))
        for bad in ("sepia", None, 3):
            with self.subTest(preset=bad), self.assertRaises(ValueError):
                to_grey.preset(bad)

    def test_never_identity(self):
        self.assertFalse(to_grey.is_identity({}))
        self.assertFalse(to_grey.is_identity(to_grey.preset("neutral")))
        self.assertFalse(to_grey.is_identity({"red": 0.5, "output": "l"}))

    def test_validate_op_round_trips_through_a_recipe(self):
        op = {"op": "to_grey", "v": 1, **to_grey.preset("red_filter")}
        checked = ops.validate_op(op)
        self.assertEqual(checked["output"], "rgb")
        self.assertEqual(checked["red"], 0.6)
        self.assertEqual(ops.step_labels([checked]), ["colour to grey"])

    # --- acceptance criteria ----------------------------------------------

    def test_acceptance_output_is_neutral_for_every_preset_and_random_weights(self):
        settings = [(name, to_grey.preset(name)) for name in to_grey.PRESETS]
        settings += [(f"random {seed}", random_weights(seed)) for seed in range(6)]
        settings.append(("all +1", {name: 1.0 for name in to_grey.RANGES}))
        settings.append(("all -1", {name: -1.0 for name in to_grey.RANGES}))
        for label, params in settings:
            for image in (random_rgb(), hue_wheel(), patch_image()):
                with self.subTest(setting=label, size=image.size):
                    out = to_grey.apply_pil(image, params)
                    self.assertEqual(out.mode, "RGB")
                    self.assertEqual(out.size, image.size)
                    r, g, b = out.split()
                    self.assertEqual(r.tobytes(), g.tobytes())
                    self.assertEqual(r.tobytes(), b.tobytes())

    def test_acceptance_raising_red_brightens_only_the_red_patches(self):
        image = patch_image()
        before = to_grey.apply_pil(image, {})
        for red in (0.2, 0.5, 1.0):
            with self.subTest(red=red):
                after = to_grey.apply_pil(image, {"red": red})
                old = patch_values(before)
                new = patch_values(after)
                for index, (name, _) in enumerate(PATCHES):
                    if name in RED_PATCHES:
                        self.assertGreater(new[name], old[name], name)
                    else:
                        self.assertEqual(
                            patch_bytes(after, index), patch_bytes(before, index), name
                        )
        # More red weight is brighter still.
        light = patch_values(to_grey.apply_pil(image, {"red": 0.3}))
        lighter = patch_values(to_grey.apply_pil(image, {"red": 0.6}))
        self.assertGreater(lighter["red"], light["red"])
        # +1 takes a pure full-strength red to white; -1 to black.
        self.assertEqual(patch_values(to_grey.apply_pil(image, {"red": 1.0}))["red"], 255)
        self.assertEqual(patch_values(to_grey.apply_pil(image, {"red": -1.0}))["red"], 0)

    def test_acceptance_preset_table(self):
        self.assertEqual(
            list(to_grey.PRESETS),
            ["neutral", "red_filter", "yellow_filter", "green_filter", "orange_filter"],
        )
        names = ("red", "yellow", "green", "cyan", "blue", "magenta")
        table = {
            "neutral": (0.0, 0.0, 0.0, 0.0, 0.0, 0.0),
            "red_filter": (0.6, 0.3, -0.3, -0.5, -0.6, 0.2),
            "yellow_filter": (0.2, 0.3, 0.1, -0.1, -0.3, -0.1),
            "green_filter": (-0.3, 0.1, 0.4, 0.1, -0.2, -0.4),
            "orange_filter": (0.4, 0.3, -0.1, -0.3, -0.5, 0.1),
        }
        for preset, weights in table.items():
            with self.subTest(preset=preset):
                self.assertEqual(to_grey.PRESETS[preset], dict(zip(names, weights)))
                self.assertEqual(to_grey.preset(preset), dict(zip(names, weights)))
                self.assertEqual(to_grey.validate(to_grey.preset(preset))["output"], "rgb")
                self.assertEqual(to_grey.matching_preset(to_grey.preset(preset)), preset)
        # preset() hands out copies: mutating one never edits the table.
        copy = to_grey.preset("red_filter")
        copy["red"] = -1.0
        self.assertEqual(to_grey.PRESETS["red_filter"]["red"], 0.6)
        self.assertIsNone(to_grey.matching_preset({"red": 0.25}))
        self.assertEqual(
            to_grey.matching_preset({**to_grey.preset("green_filter"), "output": "l"}),
            "green_filter",
        )

    def test_filter_presets_lighten_their_colour_and_darken_the_complement(self):
        image = patch_image()
        neutral = patch_values(to_grey.apply_pil(image, to_grey.preset("neutral")))
        expectations = {
            "red_filter": (("red", "dark_red"), ("cyan", "blue")),
            "orange_filter": (("red", "yellow"), ("blue", "cyan")),
            "yellow_filter": (("yellow",), ("blue",)),
            "green_filter": (("green",), ("magenta", "red")),
        }
        for preset, (lighter, darker) in expectations.items():
            values = patch_values(to_grey.apply_pil(image, to_grey.preset(preset)))
            for name in lighter:
                with self.subTest(preset=preset, lighter=name):
                    self.assertGreater(values[name], neutral[name])
            for name in darker:
                with self.subTest(preset=preset, darker=name):
                    self.assertLess(values[name], neutral[name])
            for name in ("white", "grey", "black"):
                with self.subTest(preset=preset, neutral=name):
                    self.assertEqual(values[name], neutral[name])
        # The red filter darkens a blue sky more than the yellow one does.
        red = patch_values(to_grey.apply_pil(image, to_grey.preset("red_filter")))
        orange = patch_values(to_grey.apply_pil(image, to_grey.preset("orange_filter")))
        yellow = patch_values(to_grey.apply_pil(image, to_grey.preset("yellow_filter")))
        self.assertLess(red["blue"], orange["blue"])
        self.assertLess(orange["blue"], yellow["blue"])

    # --- the formula ------------------------------------------------------

    def test_neutral_preset_matches_pillow_grey_within_one_level(self):
        for image in (random_rgb(), hue_wheel(), patch_image()):
            with self.subTest(size=image.size):
                ours = to_grey.apply_pil(image, {"output": "l"})
                pillow = image.convert("L")
                diffs = [abs(a - b) for a, b in zip(ours.tobytes(), pillow.tobytes())]
                self.assertLessEqual(max(diffs), 1)
                # Rounding differences are the exception, not the rule.
                self.assertGreater(diffs.count(0), len(diffs) * 0.9)

    def test_matches_the_pure_python_oracle(self):
        image = hue_wheel(90)
        for label, params in (
            ("neutral", {}),
            ("red_filter", to_grey.preset("red_filter")),
            ("green_filter", to_grey.preset("green_filter")),
            ("random", random_weights(7)),
        ):
            with self.subTest(setting=label):
                out = to_grey.apply_pil(image, {**params, "output": "l"})
                expected = [oracle(rgb, params) for rgb in pixels(image)]
                got = list(out.tobytes())
                # 32-bit float vs Python float: at most one level, rarely.
                diffs = [abs(a - b) for a, b in zip(got, expected)]
                self.assertLessEqual(max(diffs), 1)
                self.assertGreater(diffs.count(0), len(diffs) * 0.95)

    def grey_of(self, rgb, params):
        image = Image.new("RGB", (1, 1), rgb)
        return to_grey.apply_pil(image, {**params, "output": "l"}).getpixel((0, 0))

    def test_red_filter_keeps_shading_inside_reds(self):
        """A dark-to-bright red ramp stays a ramp under the red filter.

        Lifting toward white put every red from (64, 0, 0) to
        (200, 0, 0) in one 161..177 band. Toward each pixel's own
        brightest channel the grey rises about 0.72 level per red
        level, so it never steps back, and every second red level is
        a new grey (one level apart can round to the same grey).
        """
        red_filter = to_grey.preset("red_filter")
        ramp = Image.new("RGB", (224, 1))
        ramp.putdata([(r, 0, 0) for r in range(32, 256)])
        greys = list(to_grey.apply_pil(ramp, {**red_filter, "output": "l"}).tobytes())
        for r, before, after in zip(range(33, 256), greys, greys[1:]):
            with self.subTest(r=r):
                self.assertGreaterEqual(after, before)
        every_second = greys[::2]  # r = 32, 34, ..., 254
        for r, before, after in zip(range(34, 256, 2), every_second, every_second[1:]):
            with self.subTest(r=r, step=2):
                self.assertGreater(after, before)
        dark = self.grey_of((64, 0, 0), red_filter)
        bright = self.grey_of((200, 0, 0), red_filter)
        self.assertGreaterEqual(bright - dark, 80)

    def test_lift_pins_three_samples(self):
        # Red filter: red weight 0.6, chroma factor 1 from chroma 64 on.
        red_filter = to_grey.preset("red_filter")
        self.assertEqual(self.grey_of((64, 0, 0), red_filter), 46)  # was 161
        self.assertEqual(self.grey_of((200, 0, 0), red_filter), 144)  # was 177
        # A pure full-strength red at weight +1 still reaches white.
        self.assertEqual(self.grey_of((255, 0, 0), {"red": 1.0}), 255)

    def test_darkening_keeps_a_pale_sky_light(self):
        """Darkening goes toward each pixel's darkest channel, not black.

        A pale sky (180, 200, 244) has brightness 199 and darkest
        channel 180. Toward black it dropped to 148 with the yellow
        filter, 108 with the orange and 84 with the red (Luz's review
        of #162); toward its darkest channel it stays light, and the
        filters still darken it in their usual order.
        """
        sky = (180, 200, 244)
        self.assertEqual(self.grey_of(sky, to_grey.preset("neutral")), 199)
        self.assertEqual(self.grey_of(sky, to_grey.preset("yellow_filter")), 194)
        self.assertEqual(self.grey_of(sky, to_grey.preset("orange_filter")), 190)
        self.assertEqual(self.grey_of(sky, to_grey.preset("red_filter")), 188)
        # Every weight at -1 (full strength: its chroma is 64) takes it
        # to its darkest channel, never past it.
        self.assertEqual(
            self.grey_of(sky, {name: -1.0 for name in to_grey.RANGES}), 180
        )

    #: Fully saturated colours (darkest channel 0) under every preset,
    #: in ``to_grey.PRESETS`` order: exactly the values darkening toward
    #: black gave, because ``Y + A × (Y − 0)`` is ``Y × (1 + A)``.
    SATURATED = {
        (255, 0, 0): (76, 183, 112, 53, 148),
        (255, 255, 0): (226, 235, 235, 229, 235),
        (0, 255, 0): (150, 105, 160, 192, 135),
        (0, 255, 255): (179, 89, 161, 186, 125),
        (0, 0, 255): (29, 12, 20, 23, 15),
        (255, 0, 255): (105, 135, 95, 63, 120),
    }

    def test_fully_saturated_colours_come_out_as_before(self):
        self.assertEqual(
            list(to_grey.PRESETS),
            ["neutral", "red_filter", "yellow_filter", "green_filter", "orange_filter"],
        )
        for rgb, expected in self.SATURATED.items():
            for name, value in zip(to_grey.PRESETS, expected):
                with self.subTest(rgb=rgb, preset=name):
                    self.assertEqual(self.grey_of(rgb, to_grey.preset(name)), value)
        # Darker saturated colours too: still the toward-black value.
        for full in ((1, 0, 0), (1, 1, 0), (0, 1, 0), (0, 1, 1), (0, 0, 1), (1, 0, 1)):
            for strength in (200, 128, 64, 32):
                rgb = tuple(c * strength for c in full)
                y = 0.299 * rgb[0] + 0.587 * rgb[1] + 0.114 * rgb[2]
                for name in to_grey.PRESETS:
                    params = to_grey.preset(name)
                    amount = sum(
                        params[r] * sc.pixel_weight(rgb, center, sc.DEFAULT_WIDTH)
                        for r, center in to_grey.CENTERS
                    )
                    if amount >= 0:
                        continue
                    with self.subTest(rgb=rgb, preset=name):
                        self.assertEqual(
                            self.grey_of(rgb, params), int(y * (1.0 + amount) + 0.5)
                        )

    def test_grey_stays_between_the_darkest_and_brightest_channel(self):
        image = random_rgb()
        settings = [to_grey.preset(name) for name in to_grey.PRESETS]
        settings += [random_weights(seed) for seed in range(4)]
        settings.append({name: -1.0 for name in to_grey.RANGES})
        settings.append({name: 1.0 for name in to_grey.RANGES})
        source = pixels(image)
        for params in settings:
            with self.subTest(params=params):
                out = to_grey.apply_pil(image, {**params, "output": "l"})
                for rgb, grey in zip(source, out.tobytes()):
                    self.assertGreaterEqual(grey, min(rgb), rgb)
                    self.assertLessEqual(grey, max(rgb), rgb)

    def test_ramps_of_every_colour_stay_monotonic_under_every_preset(self):
        """Black to the colour, pure and pale: a brighter pixel is never darker.

        Toward black, a pale colour's darkening grew with its chroma
        faster than its brightness rose, so a brighter pale blue could
        turn a darker grey than a dimmer one (17 of these ramps stepped
        back, all on the darkening side). Pure colours check the
        lightening side as well.
        """
        colours = {
            "red": (255, 0, 0), "yellow": (255, 255, 0), "green": (0, 255, 0),
            "cyan": (0, 255, 255), "blue": (0, 0, 255), "magenta": (255, 0, 255),
        }
        for colour, full in colours.items():
            for saturation in (1.0, 0.5, 0.25):
                # Mixed toward white: the darkest channel is 255 × (1 − s).
                top = tuple(round(c * saturation + 255 * (1 - saturation)) for c in full)
                ramp = Image.new("RGB", (256, 1))
                ramp.putdata([tuple((c * v + 127) // 255 for c in top) for v in range(256)])
                for name in to_grey.PRESETS:
                    greys = list(
                        to_grey.apply_pil(
                            ramp, {**to_grey.preset(name), "output": "l"}
                        ).tobytes()
                    )
                    with self.subTest(colour=colour, saturation=saturation, preset=name):
                        steps_back = [
                            v for v in range(1, 256) if greys[v] < greys[v - 1]
                        ]
                        self.assertEqual(steps_back, [])

    def test_neutral_pixels_are_round_y_under_every_preset_and_output(self):
        ramp = grey_ramp()
        for name in to_grey.PRESETS:
            for output in to_grey.OUTPUTS:
                with self.subTest(preset=name, output=output):
                    out = to_grey.apply_pil(ramp, {**to_grey.preset(name), "output": output})
                    if output == "l":
                        self.assertEqual(out.mode, "L")
                        values = list(out.tobytes())
                    else:
                        self.assertEqual(out.mode, "RGB")
                        values = [pixel[0] for pixel in pixels(out)]
                        self.assertTrue(all(len(set(pixel)) == 1 for pixel in pixels(out)))
                    # A grey's Y is its own value: round(Y) = v.
                    expected = [
                        int(0.299 * v + 0.587 * v + 0.114 * v + 0.5) for v in range(256)
                    ]
                    self.assertEqual(values, expected)

    def test_neutral_pixels_never_change(self):
        ramp = grey_ramp()
        expected = bytes(range(256))
        for params in (
            {},
            to_grey.preset("red_filter"),
            {name: 1.0 for name in to_grey.RANGES},
            {name: -1.0 for name in to_grey.RANGES},
            random_weights(3),
        ):
            with self.subTest(params=params):
                out = to_grey.apply_pil(ramp, {**params, "output": "l"})
                self.assertEqual(out.tobytes(), expected)

    def test_l_output_is_the_rgb_output_single_band(self):
        image = random_rgb()
        for params in ({}, to_grey.preset("orange_filter"), random_weights(11)):
            with self.subTest(params=params):
                rgb = to_grey.apply_pil(image, params)
                grey = to_grey.apply_pil(image, {**params, "output": "l"})
                self.assertEqual(grey.mode, "L")
                self.assertEqual(grey.size, image.size)
                self.assertEqual(grey.tobytes(), rgb.split()[0].tobytes())

    def test_l_input_is_an_equal_copy_whatever_the_output(self):
        image = random_rgb().convert("L")
        for params in ({}, {"red": 0.8, "output": "rgb"}, {"blue": -0.4, "output": "l"}):
            with self.subTest(params=params):
                out = to_grey.apply_pil(image, params)
                self.assertIsNot(out, image)
                self.assertEqual(out.mode, "L")
                self.assertEqual(out.tobytes(), image.tobytes())

    def test_other_modes_convert_to_rgb(self):
        image = random_rgb().convert("RGBA")
        out = to_grey.apply_pil(image, to_grey.preset("red_filter"))
        self.assertEqual(out.mode, "RGB")
        expected = to_grey.apply_pil(image.convert("RGB"), to_grey.preset("red_filter"))
        self.assertEqual(out.tobytes(), expected.tobytes())

    def test_inputs_are_never_modified(self):
        image = hue_wheel()
        before = image.tobytes()
        params = dict(to_grey.preset("red_filter"))
        params_before = dict(params)
        out = to_grey.apply_pil(image, params)
        self.assertIsNot(out, image)
        self.assertEqual(image.tobytes(), before)
        self.assertEqual(params, params_before)

    def test_original_file_on_disk_is_byte_identical(self):
        scratch = make_scratch_dir()
        self.addCleanup(shutil.rmtree, scratch, True)
        path = scratch / "original.tiff"
        hue_wheel().save(path, format="TIFF")
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        for name in to_grey.PRESETS:
            with Image.open(path) as image:
                to_grey.apply_pil(image, {**to_grey.preset(name), "output": "l"})
        self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), digest)


class RowStripTests(unittest.TestCase):
    """Issue #351: the conversion runs in strips of rows, byte-identical.

    The mix kept selective colour's hue planes plus its own brightness,
    weight and lighten/darken bands alive at full size at once (2.1 GB
    at 24 MP with the red filter). It works pixel by pixel, so strips of
    ``_rows.STRIP_ROWS`` (512) rows give the same bytes, as for
    selective colour (#297). The fixture is taller than two strips with
    a ragged last strip (1101 = 2 x 512 + 77 rows), mixing random
    colours, a hue wheel and neutral greys.
    """

    HEIGHT = 2 * 512 + 77

    #: Every preset (the neutral mix among them), custom weights, and
    #: each with both outputs.
    CASES = tuple(
        {**weights, "output": output}
        for weights in (
            *(to_grey.preset(name) for name in to_grey.PRESETS),
            random_weights(351),
        )
        for output in to_grey.OUTPUTS
    )

    def scene(self, height=HEIGHT, width=40):
        image = random_rgb((width, height), seed=351)
        wheel = hue_wheel(width)
        for top in range(0, height, 97):
            image.paste(wheel, (0, top))
        ramp = grey_ramp().resize((width, 1))
        for top in range(50, height, 131):
            image.paste(ramp, (0, top))
        return image

    def whole_and_strips(self, image, params):
        from studio.ops import _rows

        self.assertEqual(_rows.STRIP_ROWS, 512)
        before = image.tobytes()
        with mock.patch.object(_rows, "STRIP_ROWS", 10**6):
            whole = to_grey.apply_pil(image, params)
        strips = to_grey.apply_pil(image, params)
        self.assertEqual(image.tobytes(), before)  # the input is untouched
        return whole, strips

    def test_strips_give_the_whole_image_bytes(self):
        scene = self.scene()
        for params in self.CASES:
            with self.subTest(params=params):
                whole, strips = self.whole_and_strips(scene, params)
                mode = "L" if params["output"] == "l" else "RGB"
                self.assertEqual((whole.mode, whole.size), (mode, scene.size))
                self.assertEqual((strips.mode, strips.size), (mode, scene.size))
                self.assertEqual(strips.tobytes(), whole.tobytes())

    def test_non_rgb_input_in_strips_gives_the_whole_image_bytes(self):
        scene = self.scene().convert("RGBA")
        whole, strips = self.whole_and_strips(scene, to_grey.preset("red_filter"))
        self.assertEqual(strips.mode, "RGB")
        self.assertEqual(strips.tobytes(), whole.tobytes())

    def test_l_input_is_still_an_equal_copy(self):
        scene = self.scene().convert("L")
        for params in ({}, {**to_grey.preset("red_filter"), "output": "rgb"}):
            with self.subTest(params=params):
                with mock.patch.object(to_grey, "_grey", wraps=to_grey._grey) as spy:
                    out = to_grey.apply_pil(scene, params)
                self.assertEqual(spy.call_count, 0)
                self.assertIsNot(out, scene)
                self.assertEqual(out.mode, "L")
                self.assertEqual(out.tobytes(), scene.tobytes())

    def test_the_float_planes_are_built_one_strip_at_a_time(self):
        scene = self.scene()
        with mock.patch.object(sc, "HuePlanes", wraps=sc.HuePlanes) as spy:
            to_grey.apply_pil(scene, to_grey.preset("red_filter"))
        heights = [c.args[0].size[1] for c in spy.call_args_list]
        self.assertEqual(heights, [512, 512, 77])
        # The neutral mix builds no hue planes, but its float bands are
        # per strip too.
        for params in (to_grey.preset("neutral"), to_grey.preset("red_filter")):
            with self.subTest(params=params):
                with mock.patch.object(to_grey, "_grey", wraps=to_grey._grey) as spy:
                    to_grey.apply_pil(scene, params)
                heights = [c.args[0].size[1] for c in spy.call_args_list]
                self.assertEqual(heights, [512, 512, 77])

    def test_an_image_one_strip_tall_runs_in_one_piece(self):
        image = self.scene(height=512, width=30)
        with mock.patch.object(sc, "HuePlanes", wraps=sc.HuePlanes) as planes:
            with mock.patch.object(to_grey, "_grey", wraps=to_grey._grey) as grey:
                to_grey.apply_pil(image, to_grey.preset("red_filter"))
        self.assertEqual([c.args[0].size[1] for c in planes.call_args_list], [512])
        self.assertEqual([c.args[0].size[1] for c in grey.call_args_list], [512])

    def test_one_row_either_side_of_a_strip_gives_the_whole_image_bytes(self):
        for height in (511, 513):
            image = self.scene(height=height, width=30)
            for params in (
                to_grey.preset("red_filter"),
                {**to_grey.preset("neutral"), "output": "l"},
            ):
                with self.subTest(height=height, params=params):
                    whole, strips = self.whole_and_strips(image, params)
                    self.assertEqual(strips.tobytes(), whole.tobytes())


class RenderIntegrationTests(unittest.TestCase):
    OPS = [
        {"op": "levels", "v": 1, "black": 5, "mid": 1.1, "white": 250},
        {"op": "selective_color", "v": 1, "blue_lightness": -0.2},
        {"op": "to_grey", "v": 1, "red": 0.6, "blue": -0.6},
        {"op": "sharpen", "v": 1, "amount": 1.0},
    ]

    def test_render_matches_sequential_ops(self):
        image = hue_wheel(120)
        recipe = Recipe(ops=self.OPS)
        rendered, steps = render_module.render(image, recipe)
        self.assertEqual(
            steps, ["levels", "selective colour", "colour to grey", "sharpen"]
        )
        upstream, _ = render_module.render(image, Recipe(ops=self.OPS[:2]))
        params = {k: v for k, v in recipe.ops[2].items() if k not in ("op", "v")}
        expected = to_grey.apply_pil(upstream, params)
        expected = ops.get("sharpen").apply_pil(expected, {"amount": 1.0})
        self.assertEqual(rendered.tobytes(), expected.tobytes())
        r, g, b = rendered.split()
        self.assertEqual(r.tobytes(), g.tobytes())
        self.assertEqual(r.tobytes(), b.tobytes())

    def test_l_output_renders_single_band_through_later_ops(self):
        recipe = Recipe(
            ops=[
                {"op": "to_grey", "v": 1, "output": "l"},
                {"op": "sharpen", "v": 1, "amount": 1.0},
            ]
        )
        rendered, _ = render_module.render(hue_wheel(60), recipe)
        self.assertEqual(rendered.mode, "L")

    def test_high_bit_render_refuses_the_op_by_name(self):
        with self.assertRaises(ValueError) as caught:
            render_module._fused_luts(Recipe(ops=[{"op": "to_grey", "v": 1}]))
        self.assertIn("to_grey", str(caught.exception))

    def test_render_file_falls_back_honestly_and_keeps_the_original(self):
        scratch = make_scratch_dir()
        self.addCleanup(shutil.rmtree, scratch, True)
        source = scratch / "scan.tiff"
        hue_wheel().save(source, format="TIFF")
        digest = hashlib.sha256(source.read_bytes()).hexdigest()
        recipe = Recipe(ops=[self.OPS[0], self.OPS[2]])
        for depth in ("8", "16", "48"):
            with self.subTest(depth=depth):
                out = scratch / f"out_{depth}.tiff"
                result = render_module.render_file(source, recipe, out, depth=depth)
                self.assertTrue(result["success"], result)
                self.assertEqual(result["backend"], "pil")
                self.assertEqual(result["bits_per_sample"], 8)
                self.assertTrue(result["input_unchanged"])
                if depth != "8":
                    self.assertIn("to_grey", result["error"])
                with Image.open(source) as image:
                    expected, _ = render_module.render(image, recipe)
                    if depth == "16":
                        # Depth 16 is grey: the render, then grey (issue #156).
                        expected = expected.convert("L")
                with Image.open(out) as written:
                    if depth == "16":
                        self.assertEqual(written.mode, "L")
                    self.assertEqual(written.tobytes(), expected.tobytes())
        self.assertEqual(hashlib.sha256(source.read_bytes()).hexdigest(), digest)


# --- GUI ----------------------------------------------------------------------


def _gtk_available() -> bool:
    try:
        import gi

        gi.require_version("Gtk", "4.0")
        gi.require_version("Adw", "1")
        return True
    except Exception:
        return False


GTK_AVAILABLE = _gtk_available()

if GTK_AVAILABLE:
    from studio.ui.adjust_panel import AdjustmentPanel
    from studio.ui.tools import TOOL_CLASSES
    from studio.ui.tools.to_grey_panel import (
        CUSTOM_LABEL,
        OUTPUT_LABELS,
        OUTPUT_TITLE,
        PRESET_ITEMS,
        PRESET_LABELS,
        PRESET_TITLE,
        RANGE_LABELS,
        TITLE,
        ToGreyTool,
    )


class _DisplayTestCase(unittest.TestCase):
    """Shared display canary for GUI-wiring test classes."""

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
            raise unittest.SkipTest("no display available for GUI wiring tests")
        try:
            Gtk.Window()
        except RuntimeError as exc:
            raise unittest.SkipTest(f"no usable display for GUI wiring tests: {exc}")


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class ToGreyToolTests(_DisplayTestCase):
    def make_tool(self):
        self.events = []
        return ToGreyTool(lambda: self.events.append(1))

    def select_preset(self, tool, label):
        tool.preset_row.set_selected(PRESET_LABELS.index(label))

    def test_registered_after_selective_colour_in_display_order(self):
        names = [cls.__name__ for cls in TOOL_CLASSES]
        self.assertEqual(
            names.index("ToGreyTool"), names.index("SelectiveColorTool") + 1
        )

    def test_labels_and_off_by_default(self):
        tool = self.make_tool()
        self.assertEqual(tool.switch_row.get_title(), TITLE)
        self.assertEqual(TITLE, "Convert to black and white")
        self.assertEqual(tool.preset_row.get_title(), PRESET_TITLE)
        model = tool.preset_row.get_model()
        self.assertEqual(
            [model.get_string(i) for i in range(model.get_n_items())],
            ["Neutral", "Red filter", "Yellow filter", "Green filter",
             "Orange filter", CUSTOM_LABEL],
        )
        self.assertEqual([key for key, _ in PRESET_ITEMS], list(to_grey.PRESETS))
        self.assertEqual(
            [row.get_title() for row in tool.range_rows.values()], list(RANGE_LABELS)
        )
        self.assertEqual(tool.output_row.get_title(), OUTPUT_TITLE)
        model = tool.output_row.get_model()
        self.assertEqual(
            [model.get_string(i) for i in range(model.get_n_items())], list(OUTPUT_LABELS)
        )
        self.assertFalse(tool.is_active())
        self.assertIsNone(tool.get_op())
        self.assertEqual(tool.preset_row.get_selected(), 0)  # Neutral
        # Only the switch is usable while it is off.
        self.assertTrue(tool.switch_row.get_sensitive())
        for row in tool.rows[1:]:
            self.assertFalse(row.get_sensitive())
        self.assertEqual(self.events, [])

    def test_switch_on_adds_the_neutral_op(self):
        tool = self.make_tool()
        tool.switch_row.set_active(True)
        self.assertEqual(self.events, [1])
        op = tool.get_op()
        self.assertEqual(op, {"op": "to_grey", "v": 1, **to_grey.validate({})})
        ops.validate_op(op)
        for row in tool.rows:
            self.assertTrue(row.get_sensitive())
        tool.switch_row.set_active(False)
        self.assertEqual(self.events, [1, 1])
        self.assertIsNone(tool.get_op())

    def test_a_preset_sets_six_rows_and_emits_once(self):
        tool = self.make_tool()
        tool.switch_row.set_active(True)
        self.events.clear()
        self.select_preset(tool, "Red filter")
        self.assertEqual(self.events, [1])
        op = tool.get_op()
        for name, value in to_grey.PRESETS["red_filter"].items():
            self.assertEqual(op[name], value, name)
            self.assertAlmostEqual(tool.range_rows[name].get_value(), value * 100.0)
        # Choosing "Custom" is a description, not a setting.
        self.select_preset(tool, CUSTOM_LABEL)
        self.assertEqual(self.events, [1])
        self.assertEqual(tool.get_op(), op)

    def test_each_row_edit_is_one_change_and_the_preset_follows(self):
        tool = self.make_tool()
        tool.switch_row.set_active(True)
        self.select_preset(tool, "Green filter")
        self.events.clear()
        tool.range_rows["red"].set_value(25)
        self.assertEqual(self.events, [1])
        self.assertEqual(tool.get_op()["red"], 0.25)
        self.assertEqual(tool.preset_row.get_selected(), PRESET_LABELS.index(CUSTOM_LABEL))
        # Back onto the preset's value: the dropdown shows it again, silently.
        tool.range_rows["red"].set_value(-30)
        self.assertEqual(self.events, [1, 1])
        self.assertEqual(
            tool.preset_row.get_selected(), PRESET_LABELS.index("Green filter")
        )
        tool.output_row.set_selected(1)
        self.assertEqual(self.events, [1, 1, 1])
        self.assertEqual(tool.get_op()["output"], "l")

    def test_panel_round_trip_never_emits(self):
        panel = AdjustmentPanel()
        events = []
        panel.connect("changed", lambda _p: events.append("changed"))
        recipe = Recipe(
            ops=[
                {"op": "levels", "v": 1, "black": 4, "mid": 1.0, "white": 250},
                {"op": "to_grey", "v": 1,
                 **to_grey.validate({**to_grey.preset("orange_filter"), "output": "l"})},
                {"op": "sharpen", "v": 1, "amount": 1.0},
            ]
        )
        panel.set_recipe(recipe)
        self.assertEqual(events, [])
        self.assertEqual(panel.get_recipe().to_dict(), recipe.to_dict())
        tool = panel.tools["to_grey"]
        self.assertTrue(tool.is_active())
        self.assertEqual(tool.preset_row.get_selected(), PRESET_LABELS.index("Orange filter"))
        self.assertEqual(tool.output_row.get_selected(), 1)
        # An all-zero op is still an op: the panel never drops it.
        neutral = Recipe(ops=[{"op": "to_grey", "v": 1, **to_grey.validate({})}])
        panel.set_recipe(neutral)
        self.assertEqual(panel.get_recipe().to_dict(), neutral.to_dict())
        panel.set_recipe(Recipe())
        self.assertIsNone(tool.get_op())
        self.assertFalse(tool.is_active())
        self.assertEqual(tool.preset_row.get_selected(), 0)
        self.assertEqual(events, [])

    def test_single_band_locks_the_tool_without_emitting(self):
        panel = AdjustmentPanel()
        events = []
        panel.connect("changed", lambda _p: events.append("changed"))
        tool = panel.tools["to_grey"]
        tool.switch_row.set_active(True)
        events.clear()
        panel.set_single_band(True)
        for row in tool.rows:
            self.assertFalse(row.get_sensitive())
        self.assertTrue(tool.is_active())  # the recipe keeps the op
        panel.set_single_band(False)
        for row in tool.rows:
            self.assertTrue(row.get_sensitive())
        self.assertEqual(events, [])
        # Unlocking with the switch off leaves the mix rows greyed out.
        tool.set_params(None)
        panel.set_single_band(True)
        panel.set_single_band(False)
        self.assertTrue(tool.switch_row.get_sensitive())
        for row in tool.rows[1:]:
            self.assertFalse(row.get_sensitive())
        self.assertEqual(events, [])


if __name__ == "__main__":
    unittest.main()
