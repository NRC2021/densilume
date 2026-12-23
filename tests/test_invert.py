"""Issue #88 (PAR-30): in-house colour-negative conversion, the ``invert`` op.

Headless and scanner-free; widget tests skip without a display. Covers:

- acceptance 1: a synthetic negative made from a known positive through
  the forward model (``I = base × 10^(−(dmin + n(dmax − dmin)))``,
  ``n = (P/255)^gamma``) round-trips with a mean absolute error under 3
  levels at 8-bit, with the known params and with ``Auto``'s;
- acceptance 2: fused-LUT equality as for PAR-02 — a run of invert,
  levels and curves renders within 0.5 LSB of sequential float
  application, and one invert op renders exactly like ``apply_pil``;
- acceptance 3: labelled as an in-house conversion, with no
  manufacturer or stock claims and none of the banned words;
- the ValueError contract, the L-mode rule, ``default_params`` by source
  kind, ``Auto``'s percentiles (including clip 0, which once returned
  255), inputs and files never modified;
- ``Auto`` measures inside the frame's dark border (``picture_box``):
  the film holder's edge turned River's real V550 negatives nearly black
  (PR #155); a frame without a border is measured whole, as before;
- the panel tool, the Edit pane save, the Preview window seam (#141) and
  the Guide's negative step.

Issue: https://github.com/NRC2021/densilume/issues/88

Run from the repo root:

    python3 -m unittest tests.test_invert -v
"""

import hashlib
import re
import shutil
import sys
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import studio.ops as ops  # noqa: E402
import studio.render as render_module  # noqa: E402
from studio.ops import invert  # noqa: E402
from studio.recipe import Recipe  # noqa: E402
from tests.test_edit_io import make_scratch_dir, stub_render  # noqa: E402
from tests.test_preview_seam import (  # noqa: E402
    GTK_AVAILABLE,
    _DisplayTestCase,
    _SidecarWindowCase,
    write_capture,
)

BASE = (230.0, 160.0, 110.0)
DMAX = (1.0, 1.0, 1.0)
KNOWN = {
    "base_rgb": list(BASE),
    "density_min": [0.0, 0.0, 0.0],
    "density_max": list(DMAX),
    "gamma": 1.0,
}

#: Words no software-feature label may use (ADR-0006/0009), and stock or
#: manufacturer names a conversion must not claim to match.
BANNED = re.compile(
    r"\b(AI|ICE|infrared|NegaFix|SRDx|GANE|AACO|Kodak|Fuji\w*|Portra|Ektar|"
    r"Gold|UltraMax|Superia|C-41|profile of)\b",
    re.IGNORECASE,
)


def positive_fixture(width=128, height=96):
    """A smooth, varied positive: every channel covers 0..255."""
    image = Image.new("RGB", (width, height))
    image.putdata(
        [
            ((x * 2) % 256, (y * 255) // (height - 1), ((x + y) * 3) % 256)
            for y in range(height)
            for x in range(width)
        ]
    )
    return image


def forward_negative(positive, base=BASE, dmin=(0.0, 0.0, 0.0), dmax=DMAX, gamma=1.0):
    """The forward model: a positive's scanned negative, 8-bit."""
    out = []
    for pixel in positive.getdata():
        values = []
        for c, value in enumerate(pixel):
            n = (value / 255.0) ** gamma
            density = dmin[c] + n * (dmax[c] - dmin[c])
            values.append(int(round(base[c] * 10 ** (-density))))
        out.append(tuple(values))
    image = Image.new("RGB", positive.size)
    image.putdata(out)
    return image


def mean_abs_error(a, b):
    total = sum(
        abs(x - y)
        for pa, pb in zip(a.getdata(), b.getdata())
        for x, y in zip(pa, pb)
    )
    return total / (a.width * a.height * 3)


#: A thin negative's range, like River's V550 frames: the densest film
#: is 0.35–0.45 above the base.
THIN_DMAX = (0.35, 0.4, 0.45)

#: The film holder in the scan: opaque, about 1.25 above the base in every
#: channel (the scanner's flare keeps it off zero), as measured on River's
#: frames.
HOLDER = tuple(int(round(b * 10 ** -1.25)) for b in BASE)


def tiled_negative(dmax=THIN_DMAX):
    """The fixture's negative tiled 2 × 2, so every extreme also lies well
    inside the picture, not only on its outer edge."""
    tile = forward_negative(positive_fixture(), dmax=dmax)
    width, height = tile.size
    out = Image.new("RGB", (width * 2, height * 2))
    for column in range(2):
        for row in range(2):
            out.paste(tile, (column * width, row * height))
    return out


def in_holder(picture, left=0, top=0, right=0, bottom=0):
    """``picture`` with a holder border of these widths, in pixels."""
    fill = HOLDER if picture.mode == "RGB" else HOLDER[0]
    frame = Image.new(
        picture.mode,
        (picture.width + left + right, picture.height + top + bottom),
        fill,
    )
    frame.paste(picture, (left, top))
    return frame


class RegistryTests(unittest.TestCase):
    def test_registered_in_its_canonical_slot_with_a_lut(self):
        self.assertIs(ops.REGISTRY["invert"], invert)
        order = ops.CANONICAL_ORDER
        self.assertLess(order.index("retouch"), order.index("invert"))
        self.assertLess(order.index("invert"), order.index("neutral"))
        self.assertEqual((invert.ID, invert.VERSION), ("invert", 1))
        self.assertTrue(callable(invert.lut))

    def test_value_error_contract(self):
        cases = [
            {"bogus": 1},
            {"base_rgb": [0, 100, 100]},
            {"base_rgb": [100, 100]},
            {"density_min": [-0.1, 0, 0]},
            {"density_max": [5, 1, 1]},
            {"density_min": [1.0, 0, 0], "density_max": [1.02, 1, 1]},
            {"gamma": 0.1},
            {"gamma": True},
            {"auto_clip_pct": 11},
        ]
        for params in cases:
            with self.subTest(params=params):
                with self.assertRaisesRegex(ValueError, "invert"):
                    invert.validate(params)

    def test_white_exactly_min_range_above_black_is_valid_on_the_whole_grid(self):
        # PR #155 review, item 1: 0.06 - 0.01 is 0.0499… in floats, so a
        # sidecar (or the panel's clamp) with white exactly MIN_RANGE above
        # black was rejected for 133 of the 301 black values on the
        # 0.01 grid.
        failures = []
        for step in range(301):
            black = round(step * 0.01, 2)
            white = round(black + invert.MIN_RANGE, 2)
            try:
                invert.validate(
                    {"density_min": [black] * 3, "density_max": [white] * 3}
                )
            except ValueError:
                failures.append(black)
        self.assertEqual(failures, [])

    def test_is_never_identity(self):
        self.assertFalse(invert.is_identity({}))

    def test_default_params_by_source_kind(self):
        self.assertEqual(
            invert.default_params("negative-color")["density_max"], [1.5, 1.5, 1.5]
        )
        # "positive" and "negative-bw" have their own since issue #92
        # (tests.test_invert_kinds).
        for kind in ("unknown", None):
            with self.subTest(kind=kind):
                with self.assertRaises(ValueError):
                    invert.default_params(kind)


class RoundTripTests(unittest.TestCase):
    """Acceptance 1: the forward model round-trips, MAE under 3 levels."""

    def check(self, params, negative, positive):
        before = negative.tobytes()
        back = invert.apply_pil(negative, params)
        self.assertEqual(negative.tobytes(), before)
        error = mean_abs_error(back, positive)
        self.assertLess(error, 3.0, error)
        return error

    def test_known_params_round_trip(self):
        positive = positive_fixture()
        for base, dmax, gamma in (
            (BASE, DMAX, 1.0),
            ((225.0, 150.0, 95.0), (1.2, 1.1, 1.0), 1.0),
            (BASE, DMAX, 2.2),
        ):
            with self.subTest(base=base, dmax=dmax, gamma=gamma):
                negative = forward_negative(positive, base, dmax=dmax, gamma=gamma)
                params = {
                    "base_rgb": list(base),
                    "density_min": [0.0, 0.0, 0.0],
                    "density_max": list(dmax),
                    "gamma": gamma,
                }
                self.check(params, negative, positive)

    def test_auto_params_round_trip(self):
        positive = positive_fixture()
        negative = forward_negative(positive, (225.0, 150.0, 95.0), dmax=(1.2, 1.1, 1.0))
        for clip in (0.0, 0.5):
            with self.subTest(clip=clip):
                self.check(invert.suggest_params(negative, clip_pct=clip), negative, positive)


class AutoTests(unittest.TestCase):
    def test_clip_zero_measures_the_true_base_and_range(self):
        # Regression: the percentile once returned 255 for a 100 % target.
        negative = forward_negative(positive_fixture())
        suggested = invert.suggest_params(negative, clip_pct=0.0)
        self.assertEqual(suggested["base_rgb"], list(BASE))
        for measured, expected in zip(suggested["density_max"], DMAX):
            self.assertAlmostEqual(measured, expected, delta=0.02)
        self.assertEqual(suggested["density_min"], [0.0, 0.0, 0.0])

    def test_explicit_numbers_and_the_clip_used(self):
        suggested = invert.suggest_params(forward_negative(positive_fixture()))
        self.assertEqual(suggested["auto_clip_pct"], invert.DEFAULT_CLIP_PCT)
        invert.validate(suggested)

    def test_densities_fit_the_two_digit_spin_boxes(self):
        # PR #155 review, item 6: a density such as 0.992 showed as
        # 0.99, and the spin box's own update (focus-out, Enter) then
        # rewrote the recipe and added an undo step.
        positive = positive_fixture()
        for base, dmax in ((BASE, DMAX), ((225.0, 150.0, 95.0), (1.2, 1.1, 1.0))):
            negative = forward_negative(positive, base, dmax=dmax)
            for clip in (0.0, 0.5, 2.0):
                with self.subTest(base=base, clip=clip):
                    suggested = invert.suggest_params(negative, clip_pct=clip)
                    for key in ("density_min", "density_max"):
                        for value in suggested[key]:
                            self.assertEqual(value, round(value, 2), (key, value))

    def test_bad_arguments_raise(self):
        for args in (("x",), (Image.new("RGB", (4, 4)), -1), (Image.new("RGB", (4, 4)), True)):
            with self.subTest(args=args):
                with self.assertRaises(ValueError):
                    invert.suggest_params(*args)


class BorderTests(unittest.TestCase):
    """``Auto`` measures inside the frame's dark border (River's real V550
    negatives, PR #155): the film holder's edge took 5.5–6.7% of each
    frame, counted as the densest film, and turned the picture nearly
    black."""

    #: Holder widths (left, top, right, bottom): one side, all four, and
    #: borders wider than the safety margin, up to about a tenth.
    LAYOUTS = ((14, 10, 22, 0), (24, 0, 4, 18), (0, 6, 0, 0), (5, 5, 5, 5))

    def expected_box(self, frame, layout):
        """The holder plus the safety margin on each side that has one."""
        width, height = frame.size
        margin = round(min(width, height) * invert.BORDER_MARGIN_PCT / 100)
        left, top, right, bottom = (side + margin if side else 0 for side in layout)
        return (left, top, width - right, height - bottom)

    def test_auto_measures_the_picture_not_the_holder(self):
        picture = tiled_negative()
        for layout in self.LAYOUTS:
            frame = in_holder(picture, *layout)
            before = frame.tobytes()
            with self.subTest(layout=layout):
                # Every extreme also lies inside, so with clip 0 the
                # numbers are exactly the borderless picture's.
                self.assertEqual(
                    invert.suggest_params(frame, clip_pct=0.0),
                    invert.suggest_params(picture, clip_pct=0.0),
                )
                measured = invert.suggest_params(frame)
                expected = invert.suggest_params(picture)
                for key in ("base_rgb", "density_max"):
                    for got, want in zip(measured[key], expected[key]):
                        self.assertAlmostEqual(got, want, delta=1.0 if key == "base_rgb" else 0.01)
                self.assertEqual(
                    invert.picture_box(frame), self.expected_box(frame, layout)
                )
                self.assertEqual(frame.tobytes(), before)

    def test_measured_whole_the_holder_would_turn_the_picture_dark(self):
        # The scenario is the real one: measuring the whole frame takes
        # the holder for the densest film, far above the picture's 0.45.
        frame = in_holder(tiled_negative(), 14, 10, 22, 0)
        with mock.patch.object(invert, "picture_box", lambda image: (0, 0) + image.size):
            whole = invert.suggest_params(frame)
        self.assertTrue(all(value > 1.2 for value in whole["density_max"]), whole)
        self.assertTrue(
            all(value < 0.5 for value in invert.suggest_params(frame)["density_max"])
        )

    def test_a_frame_without_a_border_is_measured_whole(self):
        for image in (
            forward_negative(positive_fixture()),
            forward_negative(positive_fixture(64, 48)),
            tiled_negative(),
            tiled_negative().convert("L"),
            Image.new("RGB", (40, 30), HOLDER),
            Image.new("RGB", (4, 4), (120, 90, 60)),
        ):
            with self.subTest(mode=image.mode, size=image.size):
                self.assertEqual(invert.picture_box(image), (0, 0) + image.size)

    def test_dense_film_along_an_edge_is_kept(self):
        # A sky as dense as the picture's densest film, along the whole top
        # edge, is picture, not border: it is not far denser than the middle.
        picture = tiled_negative()
        sky = tuple(int(round(b * 10 ** -d)) for b, d in zip(BASE, THIN_DMAX))
        picture.paste(sky, (0, 0, picture.width, 20))
        self.assertEqual(invert.picture_box(picture), (0, 0) + picture.size)

    def test_a_grey_frame_has_its_border_skipped_too(self):
        picture = tiled_negative().convert("L")
        frame = in_holder(picture, 14, 10, 22, 0)
        self.assertEqual(
            invert.picture_box(frame), self.expected_box(frame, (14, 10, 22, 0))
        )
        self.assertEqual(
            invert.suggest_params(frame, clip_pct=0.0),
            invert.suggest_params(picture, clip_pct=0.0),
        )


class FusionTests(unittest.TestCase):
    """Acceptance 2: fused-LUT equality, as for PAR-02."""

    def ramp(self):
        image = Image.new("RGB", (256, 1))
        image.putdata([(v, v, v) for v in range(256)])
        return image

    def test_a_run_matches_sequential_float_within_half_an_lsb(self):
        image = self.ramp()
        recipe_ops = [
            dict({"op": "invert", "v": 1}, **KNOWN),
            {"op": "levels", "v": 1, "black": 12, "mid": 1.2, "white": 240},
            {"op": "curves", "v": 1, "master": [[0, 0], [128, 150], [255, 255]]},
        ]
        luts = [
            ops.get(op["op"]).lut({k: v for k, v in op.items() if k not in ("op", "v")})
            for op in recipe_ops
        ]
        rendered, steps = render_module.render(image, Recipe(ops=recipe_ops))
        self.assertEqual(steps, ["negative conversion", "levels", "curves"])
        for value in range(256):
            for channel in range(3):
                current = float(value)
                for op_luts in luts:
                    current = render_module._sample_lut(op_luts[channel], current)
                actual = rendered.getpixel((value, 0))[channel]
                self.assertLessEqual(abs(actual - current), 0.5)

    def test_one_op_renders_exactly_like_apply_pil(self):
        image = forward_negative(positive_fixture(32, 24))
        rendered, _steps = render_module.render(
            image, Recipe(ops=[dict({"op": "invert", "v": 1}, **KNOWN)])
        )
        self.assertEqual(rendered.tobytes(), invert.apply_pil(image, KNOWN).tobytes())


class ModeTests(unittest.TestCase):
    def test_l_mode_converts_only_with_equal_channels(self):
        grey = Image.linear_gradient("L").resize((16, 16))
        equal = {"base_rgb": [200, 200, 200], "density_min": [0, 0, 0],
                 "density_max": [1, 1, 1]}
        self.assertEqual(invert.apply_pil(grey, equal).mode, "L")
        with self.assertRaises(ValueError):
            invert.apply_pil(grey, KNOWN)

    def test_original_file_bytes_survive(self):
        tmp = make_scratch_dir()
        self.addCleanup(shutil.rmtree, tmp, True)
        path = tmp / "neg.tiff"
        forward_negative(positive_fixture(32, 24)).save(path)
        before = hashlib.sha256(path.read_bytes()).hexdigest()
        with Image.open(path) as image:
            invert.apply_pil(image, KNOWN)
        self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), before)


class LabelTests(unittest.TestCase):
    """Acceptance 3: an in-house conversion, with no manufacturer claims."""

    def test_op_label(self):
        self.assertEqual(invert.LABEL, "negative conversion")
        self.assertIn("in-house conversion", invert.__doc__.lower())

    @unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
    def test_panel_strings_say_in_house_and_claim_nothing(self):
        from studio.ui.tools import invert_panel

        self.assertIn("In-house conversion", invert_panel.SUBTITLE)
        self.assertIn("no film manufacturer data", invert_panel.SUBTITLE)
        strings = [
            value for name, value in vars(invert_panel).items()
            if name.isupper() and isinstance(value, str)
        ]
        for text in strings:
            self.assertIsNone(BANNED.search(text), text)


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class PanelTests(_DisplayTestCase):
    def setUp(self):
        from studio.ui.adjust_panel import AdjustmentPanel

        self.changes = []
        self.panel = AdjustmentPanel()
        self.panel.connect("changed", lambda *_: self.changes.append(1))
        self.tool = self.panel.tools["invert"]

    def test_off_by_default_and_first_in_the_panel(self):
        self.assertIsNone(self.tool.get_op())
        self.assertEqual(next(iter(self.panel.tools)), "invert")
        self.assertFalse(self.tool.auto_button.get_sensitive())
        self.assertEqual(self.changes, [])

    def test_switching_on_measures_the_frame_once(self):
        negative = forward_negative(positive_fixture(64, 48))
        self.panel.set_source_image(negative)
        self.tool.switch_row.set_active(True)
        self.assertEqual(len(self.changes), 1)
        op = self.tool.get_op()
        expected = invert.suggest_params(negative)
        self.assertEqual(op["base_rgb"], expected["base_rgb"])
        self.assertEqual(op["density_max"], expected["density_max"])
        self.assertEqual(op["auto_clip_pct"], invert.DEFAULT_CLIP_PCT)

    def test_auto_and_switch_on_measure_inside_the_holder(self):
        # River's real V550 frames came out nearly black: the panel
        # measured the holder's edge as the densest film.
        picture = tiled_negative()
        frame = in_holder(picture, 14, 10, 22, 0)
        self.panel.set_source_image(frame)
        self.tool.switch_row.set_active(True)
        expected = invert.suggest_params(picture, clip_pct=0.0)["density_max"]
        for got, want in zip(self.tool.get_op()["density_max"], expected):
            self.assertAlmostEqual(got, want, delta=0.01)
        self.tool.white_spins[0].set_value(1.5)
        self.tool.auto_button.emit("clicked")
        for got, want in zip(self.tool.get_op()["density_max"], expected):
            self.assertAlmostEqual(got, want, delta=0.01)

    def test_switching_off_and_on_again_keeps_edited_values(self):
        # PR #155 review, item 4: every switch-on re-ran Auto, so a
        # before/after toggle threw manual edits away.
        negative = forward_negative(positive_fixture(64, 48))
        self.panel.set_source_image(negative)
        self.tool.switch_row.set_active(True)
        self.tool.black_spins[0].set_value(0.12)
        self.tool.base_spins[1].set_value(150.0)
        edited = self.tool.get_op()
        self.tool.switch_row.set_active(False)
        self.assertIsNone(self.tool.get_op())
        self.tool.switch_row.set_active(True)
        self.assertEqual(self.tool.get_op(), edited)
        # A recipe without the conversion (another file, an undo to
        # before it) forgets the values: the next switch-on measures.
        self.panel.set_recipe(Recipe(ops=[]))
        self.tool.switch_row.set_active(True)
        measured = invert.suggest_params(negative)
        self.assertEqual(self.tool.get_op()["density_min"], measured["density_min"])
        self.assertEqual(self.tool.get_op()["base_rgb"], measured["base_rgb"])

    def test_generic_values_before_the_frame_loads_do_not_stick(self):
        # Switched on before the frame arrived (generic values), then off:
        # the next switch-on with a frame measures it, unless the
        # photographer edited the generic values in between.
        negative = forward_negative(positive_fixture(64, 48))
        self.tool.switch_row.set_active(True)
        self.assertEqual(self.tool.get_op()["base_rgb"], [255.0, 255.0, 255.0])
        self.tool.switch_row.set_active(False)
        self.panel.set_source_image(negative)
        self.tool.switch_row.set_active(True)
        self.assertEqual(
            self.tool.get_op()["base_rgb"], invert.suggest_params(negative)["base_rgb"]
        )
        self.panel.set_recipe(Recipe(ops=[]))
        self.panel.set_source_image(None)
        self.tool.switch_row.set_active(True)
        self.tool.gamma_row.set_value(1.5)
        self.tool.switch_row.set_active(False)
        self.panel.set_source_image(negative)
        self.tool.switch_row.set_active(True)
        self.assertEqual(self.tool.get_op()["gamma"], 1.5)
        self.assertEqual(self.tool.get_op()["base_rgb"], [255.0, 255.0, 255.0])

    def test_switching_on_without_a_frame_uses_the_kind_defaults(self):
        self.panel.set_recipe(
            Recipe(ops=[], source={"path": "/scans/neg.tiff", "sha256": "0" * 64,
                                   "size": [64, 48], "kind": "negative-color"})
        )
        self.tool.switch_row.set_active(True)
        op = self.tool.get_op()
        defaults = invert.default_params("negative-color")
        self.assertEqual(op["density_max"], defaults["density_max"])
        self.assertEqual(op["base_rgb"], defaults["base_rgb"])

    def test_half_finished_density_edit_stays_valid(self):
        self.tool.switch_row.set_active(True)
        self.tool.black_spins[0].set_value(1.0)
        self.tool.white_spins[0].set_value(0.5)
        recipe = self.panel.get_recipe()   # must not raise
        op = recipe.ops[0]
        self.assertAlmostEqual(op["density_max"][0] - op["density_min"][0], invert.MIN_RANGE)

    def test_white_clamp_is_valid_for_every_black_on_the_grid(self):
        # PR #155 review, item 1: walk every black density the spin boxes
        # can show (0 to 3 in 0.01 steps) with white at its minimum, so
        # the clamp decides white; the real panel's recipe must build
        # and keep white MIN_RANGE above black on every channel.
        self.tool.switch_row.set_active(True)
        for spin in self.tool.white_spins:
            spin.set_value(0.05)
        failures = []
        for step in range(301):
            black = round(step * 0.01, 2)
            for spin in self.tool.black_spins:
                spin.set_value(black)
            try:
                op = self.panel.get_recipe().ops[0]
            except ValueError:
                failures.append(black)
                continue
            for low, high in zip(op["density_min"], op["density_max"]):
                self.assertAlmostEqual(high - low, invert.MIN_RANGE, places=6)
        self.assertEqual(failures, [])

    def test_white_clamp_writes_back_into_the_spin_box(self):
        # PR #155 probe note: the range clamp raised White density in
        # the recipe but left the spin box at the old number, so the
        # panel showed one value while another rendered, and a later
        # nudge started from the stale number. (Black 0.01 raises White
        # density's floor to black + MIN_RANGE = 0.06, so 0.02 arrives
        # as 0.06.)
        self.tool.switch_row.set_active(True)
        self.tool.black_spins[0].set_value(0.01)
        self.tool.white_spins[0].set_value(0.02)
        self.changes.clear()
        op = self.panel.get_recipe().ops[0]
        self.assertEqual(op["density_max"][0], 0.06)
        self.assertEqual(round(self.tool.white_spins[0].get_value(), 3), 0.06)
        self.assertEqual(self.changes, [])

    def test_reading_the_recipe_never_changes_a_widget(self):
        # PR #155 review: the clamp's write-back lived in the getter, so
        # get_op()/get_recipe() changed a spin box. The clamp now runs
        # when a value is edited (one change, one undo step) and a read
        # only reads.
        self.tool.switch_row.set_active(True)
        for spin in self.tool.white_spins:
            spin.set_value(0.05)
        self.changes.clear()
        self.tool.black_spins[0].set_value(0.50)
        self.assertEqual(len(self.changes), 1)
        self.assertEqual(round(self.tool.white_spins[0].get_value(), 3), 0.55)
        writes = []
        for spin in self.tool.white_spins:
            spin.connect("value-changed", lambda *_: writes.append(1))
        first = self.panel.get_recipe().ops[0]
        second = self.panel.get_recipe().ops[0]
        self.assertEqual(writes, [])
        self.assertEqual(first, second)
        self.assertEqual(first["density_max"][0], 0.55)
        self.assertEqual(len(self.changes), 1)

    def test_a_white_edit_below_the_floor_is_one_change(self):
        # PR #155 review: correcting White from inside its own handler
        # made GTK run the handler again, so one edit emitted two
        # changes. The floor is now the spin box's own lower limit.
        self.tool.switch_row.set_active(True)
        self.tool.black_spins[0].set_value(0.50)
        white = self.tool.white_spins[0]
        white.set_value(0.80)
        for name, edit in (
            ("set", lambda: white.set_value(0.20)),
            ("typed", lambda: (white.set_text("0.30"), white.update())),
        ):
            with self.subTest(edit=name):
                white.set_value(0.80)
                self.changes.clear()
                edit()
                self.assertEqual(len(self.changes), 1)
                self.assertEqual(round(white.get_value(), 3), 0.55)
                self.assertEqual(self.panel.get_recipe().ops[0]["density_max"][0], 0.55)

    def test_lowering_black_lowers_the_white_floor(self):
        self.tool.switch_row.set_active(True)
        self.tool.black_spins[0].set_value(0.90)
        self.tool.black_spins[0].set_value(0.50)
        self.tool.white_spins[0].set_value(0.56)
        self.assertEqual(round(self.tool.white_spins[0].get_value(), 3), 0.56)

    def test_loading_a_recipe_is_not_clamped_by_the_old_floor(self):
        # set_params shows Black before White, so a high Black left by
        # an edit cannot clamp the loaded White value.
        self.tool.switch_row.set_active(True)
        for spin in self.tool.black_spins:
            spin.set_value(3.0)
        self.panel.set_recipe(Recipe(ops=[dict({"op": "invert", "v": 1}, **KNOWN)]))
        self.assertEqual(self.panel.get_recipe().ops[0]["density_max"], KNOWN["density_max"])

    def test_spin_box_updates_leave_auto_values_alone(self):
        # PR #155 review, item 6: Tab through the panel after Auto (each
        # spin box updates from its 2-digit text on focus-out) must not
        # edit the recipe or emit a change.
        self.panel.set_source_image(forward_negative(positive_fixture()))
        self.tool.switch_row.set_active(True)
        measured = self.tool.get_op()
        self.changes.clear()
        for spin in self.tool.base_spins + self.tool.black_spins + self.tool.white_spins:
            spin.update()
        self.assertEqual(self.tool.get_op(), measured)
        self.assertEqual(self.changes, [])

    def test_a_hand_edit_stops_the_auto_row_claiming_auto_values(self):
        # Luz's PR #155 nit: after Auto, editing any value left the Auto
        # row at "Clip {clip:g}% — wrote explicit values", which claims
        # the shown values are what Auto wrote.
        from studio.ui.tools import invert_panel

        self.panel.set_source_image(forward_negative(positive_fixture(64, 48)))
        self.tool.switch_row.set_active(True)
        self.tool.auto_button.emit("clicked")
        self.tool.black_spins[0].set_value(0.12)
        self.assertNotIn("wrote explicit values", self.tool.auto_row.get_subtitle())
        self.assertEqual(
            self.tool.auto_row.get_subtitle(), invert_panel.AUTO_EDITED_SUBTITLE
        )
        self.assertNotIn("auto_clip_pct", self.tool.get_op())
        # validate_op fills every param, so "no clip recorded" reads
        # back from a Recipe as the schema's 0.0 default.
        self.assertEqual(self.panel.get_recipe().ops[0]["auto_clip_pct"], 0.0)

    def test_a_reload_of_the_edited_values_keeps_the_edited_subtitle(self):
        from studio.ui.tools import invert_panel

        self.panel.set_source_image(forward_negative(positive_fixture(64, 48)))
        self.tool.switch_row.set_active(True)
        self.tool.auto_button.emit("clicked")
        self.tool.black_spins[0].set_value(0.12)
        recipe = self.panel.get_recipe()
        self.changes.clear()
        self.tool.set_params(
            {k: v for k, v in recipe.ops[0].items() if k not in ("op", "v")}
        )
        self.assertNotIn("wrote explicit values", self.tool.auto_row.get_subtitle())
        self.assertEqual(
            self.tool.auto_row.get_subtitle(), invert_panel.AUTO_EDITED_SUBTITLE
        )
        self.assertEqual(self.changes, [])

    def test_reloaded_starting_values_do_not_claim_a_hand_edit(self):
        # Switched on with no frame, the tool shows the generic starting
        # values; nobody edited them, so reloading them (sidecar, undo,
        # paste) must not say "Edited by hand".
        from studio.ui.tools import invert_panel

        self.tool.switch_row.set_active(True)
        self.assertEqual(
            self.tool.auto_row.get_subtitle(), invert_panel.AUTO_IDLE_SUBTITLE
        )
        recipe = self.panel.get_recipe()
        self.panel.set_recipe(Recipe(ops=[]))
        self.panel.set_recipe(recipe)
        self.assertEqual(
            self.tool.auto_row.get_subtitle(), invert_panel.AUTO_IDLE_SUBTITLE
        )
        # One changed value is a hand edit again.
        self.tool.gamma_row.set_value(1.2)
        self.assertEqual(
            self.tool.auto_row.get_subtitle(), invert_panel.AUTO_EDITED_SUBTITLE
        )

    def test_set_recipe_round_trips_and_emits_nothing(self):
        op = dict({"op": "invert", "v": 1}, **KNOWN)
        self.panel.set_recipe(Recipe(ops=[op]))
        self.assertEqual(self.panel.get_recipe().ops[0], Recipe(ops=[op]).ops[0])
        self.panel.set_recipe(Recipe(ops=[]))
        self.assertIsNone(self.tool.get_op())
        self.assertEqual(self.changes, [])

    def test_a_grey_file_locks_the_tool(self):
        self.panel.set_single_band(True)
        self.assertFalse(self.tool.switch_row.get_sensitive())
        self.assertIn("one grey channel", self.tool.switch_row.get_tooltip_text())
        self.panel.set_single_band(False)
        self.assertTrue(self.tool.switch_row.get_sensitive())
        self.assertEqual(self.changes, [])

    def test_the_grey_lock_swaps_every_tooltip_and_restores_it(self):
        # PR #155 review: the tooltip swap is the shared
        # Tool._set_lock_tooltips, not a copy in this tool.
        from studio.ui.tools import invert_panel

        before = [row.get_tooltip_text() for row in self.tool.rows]
        self.panel.set_single_band(True)
        for row in self.tool.rows:
            self.assertEqual(row.get_tooltip_text(), invert_panel.SINGLE_BAND_TOOLTIP)
        self.panel.set_single_band(False)
        self.assertEqual([row.get_tooltip_text() for row in self.tool.rows], before)
        self.assertEqual(self.changes, [])

    def test_set_recipe_after_the_grey_lock_keeps_the_values_locked(self):
        # PR #155 review, item 2: undo, paste or a preset (set_recipe)
        # once re-enabled the value rows while the switch stayed locked.
        self.panel.set_single_band(True)
        self.panel.set_recipe(Recipe(ops=[dict({"op": "invert", "v": 1}, **KNOWN)]))
        for row in self.tool.value_rows:
            with self.subTest(row=row.get_title()):
                self.assertFalse(row.get_sensitive())
        self.assertFalse(self.tool.auto_button.get_sensitive())
        self.panel.set_recipe(Recipe(ops=[]))
        self.assertFalse(self.tool.switch_row.get_sensitive())
        for row in self.tool.value_rows:
            self.assertFalse(row.get_sensitive())
        self.assertEqual(self.changes, [])

    def test_a_grey_file_with_the_conversion_on_can_switch_it_off(self):
        # PR #155 review, item 2: a recipe with the conversion on (pasted
        # from a colour frame, a preset, a sidecar) on a grey file once
        # left the switch locked ON, and Save Edited Copy then failed.
        from studio import edit_io

        tmp = make_scratch_dir()
        self.addCleanup(shutil.rmtree, tmp, True)
        src = tmp / "grey.tiff"
        Image.linear_gradient("L").resize((32, 24)).save(src)
        self.panel.set_recipe(Recipe(ops=[dict({"op": "invert", "v": 1}, **KNOWN)]))
        self.panel.set_single_band(True)
        self.assertTrue(self.tool.switch_row.get_sensitive())
        for row in self.tool.value_rows:
            self.assertFalse(row.get_sensitive())
        self.tool.switch_row.set_active(False)
        self.assertEqual(len(self.changes), 1)
        self.assertIsNone(self.tool.get_op())
        # Off on a grey file: locked, so it cannot be switched back on.
        self.assertFalse(self.tool.switch_row.get_sensitive())
        result = edit_io.save_edit(src, self.panel.get_recipe())
        self.assertTrue(result["ok"], result)


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class EditPaneSaveTests(_DisplayTestCase):
    """The Edit pane saves a converted copy; the negative is untouched."""

    def test_save_writes_a_positive_copy(self):
        from studio import edit_io

        tmp = make_scratch_dir()
        self.addCleanup(shutil.rmtree, tmp, True)
        src = tmp / "neg.tiff"
        positive = positive_fixture(48, 36)
        forward_negative(positive).save(src)
        before = src.read_bytes()
        result = edit_io.save_edit(src, Recipe(ops=[dict({"op": "invert", "v": 1}, **KNOWN)]))
        self.assertTrue(result["ok"], result)
        with Image.open(result["render"]) as out:
            self.assertLess(mean_abs_error(out.convert("RGB"), positive), 3.0)
        self.assertEqual(src.read_bytes(), before)
        self.assertIsNotNone(stub_render)  # the shared helper stays importable


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class PreviewWindowTests(_SidecarWindowCase):
    """The #141 seam with the conversion: no raise, honest names."""

    def test_switching_on_does_not_raise_and_stays_out_of_the_exposure(self):
        window = self.make_window()
        tool = window._adjust_panel.tools["invert"]
        with mock.patch.object(window, "_request_live_preview") as live:
            tool.switch_row.set_active(True)
        self.assertTrue(live.called)
        self.assertNotIn("invert", window._canvas.exposures[0])

    def test_load_toast_names_the_conversion(self):
        from studio import recipe as recipe_module

        capture = write_capture(self.tmp / "neg.tiff")
        recipe_module.save_sidecar(
            Recipe(ops=[dict({"op": "invert", "v": 1}, **KNOWN)]), capture
        )
        window = self.make_window()
        # Since #158 (PR #245) the window holds and applies every tool it
        # shows, so the toast no longer names tools as not applied.
        self.assertEqual(
            self.apply(window, capture),
            ["Settings loaded from neg.tiff"],
        )


class GuideTests(unittest.TestCase):
    def test_the_negative_step_names_the_op(self):
        from studio.guide_steps import STEPS

        step = next(s for s in STEPS if s.id == "negative")
        self.assertEqual(step.op_ids, ("invert",))
        self.assertIn("invert", ops.REGISTRY)


if __name__ == "__main__":
    unittest.main()
