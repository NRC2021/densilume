"""Issue #92 (PAR-34): black-and-white negative and slide (positive) modes.

The in-house conversion (the ``invert`` op, issue #88) gains an optional
``kind`` param, one of the recipe's source kinds: ``negative-color``
(absent: today's conversion, byte-identical), ``negative-bw`` (one grey
density curve, neutral output, no orange-mask handling) and ``positive``
(a slide: no inversion). Headless and scanner-free; widget tests skip
without a display. Covers the issue's three acceptance boxes:

- B&W output is neutral (R = G = B): ``BlackAndWhiteTests``,
  ``RenderTests``;
- positive mode inverts nothing: ``PositiveTests``;
- the kind persists in the recipe: ``PersistenceTests`` (the op's
  ``kind`` and ``source.kind`` through save and load, the Edit pane save,
  the scan's sidecar from its Film Type, Save Settings to Capture);

plus the pin on today's colour-negative output (``ColourPinTests``), the
ValueError contract, and the conversion tool's one kind choice
(``PanelTests``).

Issue: https://github.com/NRC2021/densilume/issues/92

Run from the repo root:

    python3 -m unittest tests.test_invert_kinds -v
"""

import hashlib
import shutil
import sys
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import studio.recipe as recipe_module  # noqa: E402
from studio import edit_io, jobs  # noqa: E402
from studio import render as render_module  # noqa: E402
from studio.ops import invert  # noqa: E402
from studio.recipe import Recipe  # noqa: E402
from tests.test_edit_io import make_scratch_dir  # noqa: E402
from tests.test_invert import (  # noqa: E402
    KNOWN,
    forward_negative,
    in_holder,
    positive_fixture,
    tiled_negative,
)
from tests.test_jobs import _JobsTestCase, make_exposure  # noqa: E402
from tests.test_preview_seam import (  # noqa: E402
    GTK_AVAILABLE,
    _DisplayTestCase,
    _SidecarWindowCase,
    write_capture,
)


def _digest(image):
    """A content hash of a PIL image: mode, size and pixel bytes."""
    return hashlib.sha256(
        image.mode.encode() + repr(image.size).encode() + image.tobytes()
    ).hexdigest()


def _op(**params):
    return dict({"op": "invert", "v": 1}, **params)


def bw_negative(width=96, height=64):
    """A stand-in for a B&W negative scanned in colour.

    A neutral density ramp, but the scanner's channels disagree a little
    (as RES-03 §5.1 says they do before calibration), so a per-channel
    conversion would not come out neutral.
    """
    image = Image.new("RGB", (width, height))
    data = []
    for y in range(height):
        for x in range(width):
            grey = 30 + (x * 200) // (width - 1)
            data.append((min(255, grey + 6), grey, max(0, grey - 5 + y % 3)))
    image.putdata(data)
    return image


class ColourPinTests(unittest.TestCase):
    """Today's colour-negative conversion is byte-identical (no new version)."""

    #: Taken on origin/main 61c99e2, before #92: the conversion with the
    #: known params, with Auto's params, and Auto inside a holder border.
    KNOWN_DIGEST = "24d73a9352fe22443ff2806f2fd40f9a6938aa8cf1520298c5db1d0f7abc6769"
    AUTO_DIGEST = "adc53be3afed684b5047736d03313d6e806e272753247f6e506bb185068ae012"
    HELD_DIGEST = "414c564b9570cc422a5ff997dce37afd3473cb27ea92e6cc7ee95b1fed13e428"
    LUT_DIGEST = "7c3e572113196df12514819b3bb594c3f3de493ee0020b74ef70406c3eef0260"

    def setUp(self):
        self.negative = forward_negative(positive_fixture())

    def test_known_params_render_the_same_bytes(self):
        self.assertEqual(_digest(invert.apply_pil(self.negative, KNOWN)), self.KNOWN_DIGEST)
        explicit = dict(KNOWN, kind="negative-color")
        self.assertEqual(
            _digest(invert.apply_pil(self.negative, explicit)), self.KNOWN_DIGEST
        )

    def test_auto_measures_and_renders_the_same(self):
        auto = invert.suggest_params(self.negative)
        self.assertEqual(
            auto,
            {
                "base_rgb": [230.0, 160.0, 108.0],
                "density_min": [0.0, 0.0, 0.0],
                "density_max": [1.0, 1.0, 0.99],
                "gamma": 1.0,
                "auto_clip_pct": 0.5,
            },
        )
        self.assertEqual(_digest(invert.apply_pil(self.negative, auto)), self.AUTO_DIGEST)
        held = in_holder(tiled_negative(), 6, 5, 7, 4)
        held_auto = invert.suggest_params(held)
        self.assertEqual(_digest(invert.apply_pil(held, held_auto)), self.HELD_DIGEST)

    def test_lut_and_version_are_unchanged(self):
        self.assertEqual(
            hashlib.sha256(repr(invert.lut(KNOWN)).encode()).hexdigest(), self.LUT_DIGEST
        )
        self.assertEqual(invert.VERSION, 1)

    def test_a_colour_op_normalises_without_a_kind(self):
        # Absent stays absent, and an explicit colour kind normalises
        # away, so a colour recipe saves and hashes exactly as before.
        self.assertNotIn("kind", invert.validate(KNOWN))
        self.assertNotIn("kind", invert.validate(dict(KNOWN, kind="negative-color")))
        before = Recipe(ops=[_op(**KNOWN)])
        explicit = Recipe(ops=[_op(**dict(KNOWN, kind="negative-color"))])
        self.assertEqual(
            recipe_module.recipe_hash(before), recipe_module.recipe_hash(explicit)
        )


class KindContractTests(unittest.TestCase):
    def test_the_kinds_are_the_recipe_source_kinds(self):
        self.assertEqual(
            invert.KINDS, ("negative-color", "negative-bw", "positive")
        )
        for kind in invert.KINDS:
            self.assertIn(kind, recipe_module.SOURCE_KINDS)

    def test_a_bad_kind_raises_naming_the_param(self):
        for bad in ("unknown", "slide", "", None, 1, True):
            with self.subTest(kind=bad):
                with self.assertRaisesRegex(ValueError, r"invert\.kind"):
                    invert.validate(dict(KNOWN, kind=bad))

    def test_the_kind_is_kept_by_validation(self):
        for kind in ("negative-bw", "positive"):
            with self.subTest(kind=kind):
                self.assertEqual(invert.validate(dict(KNOWN, kind=kind))["kind"], kind)

    def test_default_params_for_every_kind(self):
        self.assertNotIn("kind", invert.default_params("negative-color"))
        self.assertEqual(invert.default_params("negative-bw")["kind"], "negative-bw")
        self.assertEqual(invert.default_params("positive")["kind"], "positive")
        for kind in ("unknown", None, "slide"):
            with self.subTest(kind=kind):
                with self.assertRaises(ValueError):
                    invert.default_params(kind)

    def test_suggest_params_takes_the_kind(self):
        negative = bw_negative()
        self.assertEqual(
            invert.suggest_params(negative, kind="negative-bw")["kind"], "negative-bw"
        )
        self.assertEqual(
            invert.suggest_params(negative, kind="positive")["kind"], "positive"
        )
        self.assertNotIn("kind", invert.suggest_params(negative))
        with self.assertRaisesRegex(ValueError, "kind"):
            invert.suggest_params(negative, kind="unknown")


class BlackAndWhiteTests(unittest.TestCase):
    """Acceptance 1: B&W output is neutral (R = G = B)."""

    def test_output_is_neutral_where_the_channels_disagree(self):
        negative = bw_negative()
        params = invert.suggest_params(negative, kind="negative-bw")
        out = invert.apply_pil(negative, params)
        self.assertEqual(out.mode, "RGB")
        red, green, blue = out.split()
        self.assertEqual(red.tobytes(), green.tobytes())
        self.assertEqual(green.tobytes(), blue.tobytes())
        # The colour conversion of the same frame is not neutral: the
        # neutrality comes from the B&W mode.
        colour = invert.apply_pil(negative, invert.suggest_params(negative))
        r, g, b = colour.split()
        self.assertNotEqual(r.tobytes(), b.tobytes())

    def test_one_density_curve_on_the_grey_of_the_scan(self):
        negative = bw_negative()
        params = dict(KNOWN, kind="negative-bw")
        out = invert.apply_pil(negative, params)
        mean = [sum(params[key]) / 3.0 for key in ("base_rgb", "density_min", "density_max")]
        single = dict(
            KNOWN,
            base_rgb=[mean[0]] * 3,
            density_min=[mean[1]] * 3,
            density_max=[mean[2]] * 3,
        )
        expected = invert.apply_pil(negative.convert("L"), single)
        self.assertEqual(out.getchannel("G").tobytes(), expected.tobytes())

    def test_denser_film_comes_out_lighter(self):
        out = invert.apply_pil(bw_negative(), dict(KNOWN, kind="negative-bw"))
        row = [out.getpixel((x, 10))[0] for x in range(out.width)]
        self.assertEqual(row, sorted(row, reverse=True))
        self.assertGreater(row[0], row[-1])

    def test_a_grey_file_stays_grey(self):
        grey = bw_negative().convert("L")
        out = invert.apply_pil(grey, dict(KNOWN, kind="negative-bw"))
        self.assertEqual(out.mode, "L")

    def test_no_per_channel_lut(self):
        params = dict(KNOWN, kind="negative-bw")
        self.assertFalse(invert.has_lut(params))
        self.assertTrue(invert.has_lut(KNOWN))
        self.assertTrue(invert.has_lut(dict(KNOWN, kind="positive")))
        with self.assertRaisesRegex(ValueError, "black-and-white"):
            invert.lut(params)

    def test_the_input_is_never_modified(self):
        negative = bw_negative()
        before = negative.tobytes()
        invert.apply_pil(negative, dict(KNOWN, kind="negative-bw"))
        self.assertEqual(negative.tobytes(), before)


class PositiveTests(unittest.TestCase):
    """Acceptance 2: positive mode inverts nothing."""

    def test_the_slide_defaults_leave_the_scan_as_it_is(self):
        slide = positive_fixture()
        out = invert.apply_pil(slide, invert.default_params("positive"))
        self.assertEqual(out.tobytes(), slide.tobytes())

    def test_every_table_rises_with_the_scan_value(self):
        settings = (
            invert.default_params("positive"),
            dict(KNOWN, kind="positive"),
            invert.suggest_params(positive_fixture(), kind="positive"),
            dict(KNOWN, kind="positive", gamma=2.2, density_min=[0.1, 0.2, 0.0]),
        )
        for params in settings:
            for channel, table in enumerate(invert.lut(params)):
                with self.subTest(params=params, channel=channel):
                    self.assertEqual(table, sorted(table))
                    self.assertLess(table[0], table[255])
        # Today's colour conversion falls: it inverts.
        for table in invert.lut(KNOWN):
            self.assertGreater(table[0], table[255])

    def test_auto_stretches_each_channel_without_inverting(self):
        slide = Image.new("RGB", (64, 32))
        slide.putdata(
            [(40 + x * 2, 60 + x, 20 + x * 3) for _y in range(32) for x in range(64)]
        )
        params = invert.suggest_params(slide, clip_pct=0.0, kind="positive")
        out = invert.apply_pil(slide, params)
        for channel in range(3):
            values = [out.getpixel((x, 5))[channel] for x in range(64)]
            with self.subTest(channel=channel):
                self.assertEqual(values, sorted(values))
                self.assertEqual((values[0], values[-1]), (0, 255))

    def test_white_density_is_shown_white_and_black_density_black(self):
        params = dict(
            KNOWN, kind="positive", base_rgb=[200.0] * 3,
            density_min=[0.0] * 3, density_max=[1.0] * 3,
        )
        tables = invert.lut(params)
        self.assertAlmostEqual(tables[0][200], 255.0)
        self.assertAlmostEqual(tables[0][20], 0.0)


class RenderTests(unittest.TestCase):
    """The render engine runs the B&W mode outside the per-channel LUT run."""

    def test_bw_then_levels_and_curves_render_neutral_and_as_applied_in_turn(self):
        negative = bw_negative()
        bw = _op(**invert.suggest_params(negative, kind="negative-bw"))
        levels = {"op": "levels", "v": 1, "black": 10, "mid": 1.2, "white": 240}
        recipe = Recipe(ops=[bw, levels])
        rendered, steps = render_module.render(negative, recipe)
        red, green, blue = rendered.split()
        self.assertEqual(red.tobytes(), blue.tobytes())
        self.assertEqual(green.tobytes(), blue.tobytes())
        # invert runs on its own; levels alone runs as its apply_pil.
        expected = render_module.render(
            invert.apply_pil(negative, invert.validate(
                {k: v for k, v in bw.items() if k not in ("op", "v")}
            )),
            Recipe(ops=[levels]),
        )[0]
        self.assertEqual(rendered.tobytes(), expected.tobytes())
        self.assertEqual(steps[0], invert.LABEL)

    def test_a_deep_render_of_a_bw_recipe_says_it_used_8_bit(self):
        tmp = make_scratch_dir()
        self.addCleanup(shutil.rmtree, tmp, True)
        src = tmp / "bw.tiff"
        bw_negative().save(src)
        recipe = Recipe(ops=[_op(**dict(KNOWN, kind="negative-bw"))])
        result = render_module.render_file(src, recipe, tmp / "out.tiff", depth="48")
        self.assertTrue(result["success"], result)
        self.assertEqual(result["backend"], "pil")
        self.assertIn("black-and-white", result["error"])


class PersistenceTests(_JobsTestCase):
    """Acceptance 3: the kind persists in the recipe."""

    def test_the_op_kind_and_the_source_kind_survive_save_and_load(self):
        src = self.tmp / "slide.tiff"
        positive_fixture(32, 24).save(src)
        recipe = Recipe(
            ops=[_op(**dict(KNOWN, kind="negative-bw"))],
            source=recipe_module.source_from_file(src, kind="negative-bw"),
        )
        path = self.tmp / "settings.json"
        recipe_module.save(recipe, path)
        loaded = recipe_module.load(path)
        self.assertEqual(loaded.ops[0]["kind"], "negative-bw")
        self.assertEqual(loaded.source["kind"], "negative-bw")

    def test_the_film_type_maps_to_the_source_kind(self):
        self.assertEqual(
            recipe_module.source_kind_for_film_type("Positive Film"), "positive"
        )
        self.assertEqual(
            recipe_module.source_kind_for_film_type("Negative Film"), "negative-color"
        )
        for other in (None, "", "Reflective", 3):
            with self.subTest(film_type=other):
                self.assertEqual(recipe_module.source_kind_for_film_type(other), "unknown")

    def test_a_slide_scan_records_positive_in_its_sidecar(self):
        result = jobs.run_exposure(
            make_exposure(sharpen=1.0),
            str(self.tmp),
            "slide",
            {"depth": "8", "source": "Transparency Unit", "film_type": "Positive Film"},
        )
        self.assertTrue(result["ok"], result["error"])
        saved = recipe_module.load(result["sidecar"])
        self.assertEqual(saved.source["kind"], "positive")

    def test_a_negative_scan_records_negative_color(self):
        result = jobs.run_exposure(
            make_exposure(sharpen=1.0),
            str(self.tmp),
            "neg",
            {"depth": "8", "source": "Transparency Unit", "film_type": "Negative Film"},
        )
        self.assertTrue(result["ok"], result["error"])
        saved = recipe_module.load(result["sidecar"])
        self.assertEqual(saved.source["kind"], "negative-color")

    def test_a_flatbed_scan_stays_unknown(self):
        result = jobs.run_exposure(
            make_exposure(sharpen=1.0), str(self.tmp), "print", {"depth": "8"}
        )
        self.assertTrue(result["ok"], result["error"])
        self.assertEqual(recipe_module.load(result["sidecar"]).source["kind"], "unknown")

    def test_an_edit_pane_save_keeps_the_source_kind(self):
        src = self.tmp / "slide.tiff"
        positive_fixture(32, 24).save(src)
        recipe = Recipe(
            ops=[_op(**dict(KNOWN, kind="positive"))],
            source=recipe_module.source_from_file(src, kind="positive"),
        )
        result = edit_io.save_edit(src, recipe)
        self.assertTrue(result["ok"], result)
        saved = recipe_module.load(result["sidecar"])
        self.assertEqual(saved.source["kind"], "positive")
        self.assertEqual(saved.ops[0]["kind"], "positive")


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class SaveSettingsTests(_SidecarWindowCase):
    """Save Settings to Capture keeps the kind the scan recorded."""

    def test_save_settings_keeps_the_recorded_kind(self):
        capture = write_capture(self.tmp / "slide.tiff")
        recipe_module.save_sidecar(
            Recipe(ops=[], source=recipe_module.source_from_file(capture, kind="positive")),
            capture,
        )
        window = self.make_window()
        exposure = window._canvas.exposures[0]
        exposure["capture_path"] = str(capture)
        exposure["sharpen"] = 2.0
        with mock.patch.object(window, "show_toast", lambda *_: None, create=True):
            window._on_save_recipe(None)
        saved = recipe_module.load(recipe_module.sidecar_path(capture))
        self.assertEqual(saved.source["kind"], "positive")


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class PanelTests(_DisplayTestCase):
    """One kind choice in the conversion tool; no new screen."""

    def setUp(self):
        from studio.ui.adjust_panel import AdjustmentPanel
        from studio.ui.tools import invert_panel

        self.strings = invert_panel
        self.changes = []
        self.panel = AdjustmentPanel()
        self.panel.connect("changed", lambda *_: self.changes.append(1))
        self.tool = self.panel.tools["invert"]

    def _source(self, kind, image=None):
        tmp = make_scratch_dir()
        self.addCleanup(shutil.rmtree, tmp, True)
        path = tmp / "frame.tiff"
        (image or positive_fixture(32, 24)).save(path)
        return recipe_module.source_from_file(path, kind=kind)

    def _select(self, kind):
        self.tool.kind_row.set_selected(invert.KINDS.index(kind))

    def test_the_kind_row_sits_under_the_switch_with_three_choices(self):
        self.assertIs(self.tool.rows[1], self.tool.kind_row)
        model = self.tool.kind_row.get_model()
        labels = [model.get_string(i) for i in range(model.get_n_items())]
        self.assertEqual(labels, [self.strings.KIND_LABELS[k] for k in invert.KINDS])
        self.assertEqual(self.tool.kind_row.get_title(), self.strings.KIND_TITLE)
        self.assertFalse(self.tool.kind_row.get_sensitive())  # off: like the values

    def test_a_slide_scan_suggests_the_slide_mode(self):
        slide = positive_fixture(64, 48)
        self.panel.set_recipe(Recipe(ops=[], source=self._source("positive")))
        self.panel.set_source_image(slide)
        self.assertEqual(self.tool.kind_row.get_selected(), invert.KINDS.index("positive"))
        self.tool.switch_row.set_active(True)
        op = self.tool.get_op()
        self.assertEqual(op["kind"], "positive")
        self.assertEqual(op["base_rgb"], invert.suggest_params(slide, kind="positive")["base_rgb"])
        self.assertEqual(len(self.changes), 1)

    def test_a_negative_or_unknown_source_starts_as_a_colour_negative(self):
        for kind in ("negative-color", "unknown"):
            with self.subTest(kind=kind):
                self.panel.set_recipe(Recipe(ops=[], source=self._source(kind)))
                self.tool.switch_row.set_active(True)
                self.assertNotIn("kind", self.tool.get_op())
                self.tool.switch_row.set_active(False)

    def test_picking_black_and_white_measures_again_as_one_change(self):
        negative = bw_negative()
        self.panel.set_source_image(negative)
        self.tool.switch_row.set_active(True)
        self.changes.clear()
        self._select("negative-bw")
        self.assertEqual(len(self.changes), 1)
        op = self.tool.get_op()
        expected = invert.suggest_params(negative, kind="negative-bw")
        self.assertEqual(op["kind"], "negative-bw")
        self.assertEqual(op["base_rgb"], expected["base_rgb"])
        self.assertEqual(op["density_max"], expected["density_max"])
        self.assertEqual(len(set(op["base_rgb"])), 1)

    def test_a_black_and_white_edit_moves_all_three_channels(self):
        self.tool.switch_row.set_active(True)
        self._select("negative-bw")
        self.changes.clear()
        self.tool.white_spins[1].set_value(1.2)
        self.assertEqual(len(self.changes), 1)
        self.assertEqual(self.tool.get_op()["density_max"], [1.2, 1.2, 1.2])
        self.tool.black_spins[2].set_value(0.1)
        self.assertEqual(self.tool.get_op()["density_min"], [0.1, 0.1, 0.1])

    def test_slide_mode_names_white_and_black_the_slide_way(self):
        self.tool.switch_row.set_active(True)
        self._select("positive")
        self.assertEqual(self.tool.black_row.get_title(), self.strings.WHITE_TITLE)
        self.assertEqual(self.tool.white_row.get_title(), self.strings.BLACK_TITLE)
        self.assertEqual(self.tool.switch_row.get_subtitle(), self.strings.KIND_SUBTITLES["positive"])
        self._select("negative-color")
        self.assertEqual(self.tool.black_row.get_title(), self.strings.BLACK_TITLE)
        self.assertEqual(self.tool.white_row.get_title(), self.strings.WHITE_TITLE)
        self.assertEqual(self.tool.switch_row.get_subtitle(), self.strings.SUBTITLE)

    def test_set_recipe_shows_the_kind_and_emits_nothing(self):
        op = _op(**dict(KNOWN, kind="negative-bw"))
        self.panel.set_recipe(Recipe(ops=[op], source=self._source("negative-color")))
        self.assertEqual(self.tool.kind_row.get_selected(), invert.KINDS.index("negative-bw"))
        self.assertEqual(self.panel.get_recipe().ops[0], Recipe(ops=[op]).ops[0])
        self.panel.set_recipe(Recipe(ops=[_op(**KNOWN)]))
        self.assertEqual(self.tool.kind_row.get_selected(), 0)
        self.assertNotIn("kind", self.panel.get_recipe().ops[0])
        self.assertEqual(self.changes, [])

    def test_choosing_while_switched_off_changes_nothing(self):
        # The row follows the value rows: insensitive while off, and a
        # programmatic change there emits nothing and adds no op.
        self._select("positive")
        self.assertIsNone(self.tool.get_op())
        self.assertEqual(self.changes, [])

    def test_kind_strings_claim_nothing(self):
        from tests.test_invert import BANNED

        texts = [self.strings.KIND_TITLE, self.strings.KIND_SUBTITLE, self.strings.KIND_TOOLTIP]
        texts += list(self.strings.KIND_LABELS.values())
        texts += list(self.strings.KIND_SUBTITLES.values())
        for text in texts:
            self.assertIsNone(BANNED.search(text), text)
        for kind, text in self.strings.KIND_SUBTITLES.items():
            self.assertIn("no film manufacturer data", text, kind)


if __name__ == "__main__":
    unittest.main()
