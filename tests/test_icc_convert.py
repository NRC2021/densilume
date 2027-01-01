"""Issue #108 — colours are converted to the output profile, not only tagged.

Headless and scanner-free. Covers the issue's checks:

- an sRGB -> Adobe RGB -> sRGB round trip stays within tolerance on 729
  patches, and one way agrees with the colour maths done by hand;
- the embedded profile is the one the pixels were converted to, both in
  a render (``render_file``) and in an export;
- the manifest records the intent and both profiles.

Also: a recipe without colour settings is written, hashed and rendered
as before; its settings survive every tool that rebuilds a recipe; grey
pictures never get a colour profile (#205); what can't be converted is
left as it was, with the reason; originals keep their bytes.

The Adobe RGB profile is made by ``tests/_icc_fixtures.py``, so nothing
depends on this computer's profile files.

Issue: https://github.com/NRC2021/densilume/issues/108

Run from the repo root:

    python3 -m unittest tests.test_icc_convert -v
"""

import ast
import io
import itertools
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from PIL import Image, ImageCms  # noqa: E402

from studio import auto, edit_io, icc, recipe_edit  # noqa: E402
from studio import recipe as recipes  # noqa: E402
from studio.adapters.base import sha256_file  # noqa: E402
from studio.export import export_scan  # noqa: E402
from studio.recipe import NewerRecipeError, Recipe, recipe_hash  # noqa: E402
from studio.render import render, render_file  # noqa: E402
from tests._icc_fixtures import (  # noqa: E402
    ADOBE_GAMMA,
    ADOBE_PRIMARIES,
    make_rgb_profile,
)
from tests.test_icc import gray_profile_bytes, write_rgb16_tiff  # noqa: E402

_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None

SRGB = icc.builtin_srgb_bytes()
ADOBE = make_rgb_profile()
GREY = gray_profile_bytes()
LEVELS = {"op": "levels", "v": 1, "black": 10, "mid": 1.2, "white": 240}
SATURATION = {"op": "saturation", "v": 1, "saturation": 0.4}
TO_GREY = {"op": "to_grey", "v": 1}
ADOBE_COLOUR = {"working": "adobe_rgb", "intent": "perceptual"}
#: sRGB's own primaries, adapted to D50, for the hand calculation.
SRGB_PRIMARIES = (
    (0.43607, 0.22249, 0.01392), (0.38515, 0.71687, 0.09708), (0.14307, 0.06061, 0.71410),
)


def make_patches():
    """729 colours: every mix of nine levels per channel."""
    levels = (0, 32, 64, 96, 128, 160, 192, 224, 255)
    image = Image.new("RGB", (27, 27))
    image.putdata(list(itertools.product(levels, repeat=3)))
    return image


def make_ramp(mode="RGB", size=(64, 16)):
    ramp = Image.linear_gradient("L").rotate(90).resize(size)
    red = Image.merge("RGB", (ramp, ramp.transpose(Image.Transpose.FLIP_LEFT_RIGHT), ramp))
    if mode == "RGBA":
        red.putalpha(ramp)
        return red
    return red.convert(mode)


def convert_by_hand(rgb):
    """sRGB -> Adobe RGB with the published formulas, no colour library."""
    linear = [
        v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4
        for v in (value / 255 for value in rgb)
    ]
    x, y, z = (sum(c * p[i] for c, p in zip(linear, SRGB_PRIMARIES)) for i in range(3))
    # Solve ADOBE_PRIMARIES * out = (x, y, z) by Cramer's rule.
    (a, d, g), (b, e, h), (c, f, i) = ADOBE_PRIMARIES

    def det(m):
        return (
            m[0][0] * (m[1][1] * m[2][2] - m[1][2] * m[2][1])
            - m[0][1] * (m[1][0] * m[2][2] - m[1][2] * m[2][0])
            + m[0][2] * (m[1][0] * m[2][1] - m[1][1] * m[2][0])
        )

    rows = [[a, b, c], [d, e, f], [g, h, i]]
    whole = det(rows)
    out = []
    for column in range(3):
        swapped = [
            [value if index != column else target for index, value in enumerate(row)]
            for row, target in zip(rows, (x, y, z))
        ]
        value = min(1.0, max(0.0, det(swapped) / whole))
        out.append(255 * value ** (1 / ADOBE_GAMMA))
    return out


class ScratchCase(unittest.TestCase):
    """A scratch folder, and named profiles that come from the fixtures."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pn-icc-convert-", dir=_SCRATCH_BASE))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        library = self.tmp / "profiles"
        library.mkdir()
        (library / "sRGB.icc").write_bytes(SRGB)
        (library / "AdobeCompat-v2.icc").write_bytes(ADOBE)
        self.use_profiles(library)

    def use_profiles(self, *folders):
        patcher = mock.patch.object(icc, "profile_search_dirs", return_value=list(folders))
        patcher.start()
        self.addCleanup(patcher.stop)

    def save(self, image, name="picture.tiff", **options):
        path = self.tmp / name
        image.save(path, **options)
        return path

    def read(self, path):
        with Image.open(path) as image:
            image.load()
            return image.copy(), image.info.get("icc_profile")


class ConvertImageTests(unittest.TestCase):
    def test_a_round_trip_through_adobe_rgb_stays_within_tolerance(self):
        patches = make_patches()
        for intent in icc.INTENTS:
            with self.subTest(intent=intent):
                there = icc.convert_image(patches, SRGB, ADOBE, intent)
                back = icc.convert_image(there, ADOBE, SRGB, intent)
                errors = [abs(a - b) for a, b in zip(patches.tobytes(), back.tobytes())]
                self.assertLessEqual(max(errors), 6)
                self.assertLessEqual(sum(errors) / len(errors), 1.0)
                self.assertNotEqual(there.tobytes(), patches.tobytes())

    def test_the_colours_agree_with_the_maths_done_by_hand(self):
        patches = make_patches()
        converted = icc.convert_image(patches, SRGB, ADOBE)
        for before, after in zip(patches.getdata(), converted.getdata()):
            for got, expected in zip(after, convert_by_hand(before)):
                # Near black one level is a very small step of light.
                self.assertLessEqual(
                    abs(got - expected), 2 if max(before) > 64 else 5, (before, after)
                )
        red = icc.convert_image(Image.new("RGB", (1, 1), (255, 0, 0)), SRGB, ADOBE)
        self.assertLessEqual(abs(red.getpixel((0, 0))[0] - 219), 1)

    def test_the_input_is_unchanged_and_the_result_carries_the_target(self):
        for mode in ("RGB", "RGBA"):
            with self.subTest(mode=mode):
                image = make_ramp(mode)
                image.info["dpi"] = (300, 300)
                before, info = image.tobytes(), dict(image.info)
                converted = icc.convert_image(image, SRGB, ADOBE)
                self.assertEqual((image.tobytes(), image.info), (before, info))
                self.assertEqual((converted.mode, converted.size), (mode, image.size))
                self.assertEqual(converted.info, {**info, "icc_profile": ADOBE})
                again = icc.convert_image(image, SRGB, ADOBE)
                self.assertEqual(again.tobytes(), converted.tobytes())

    def test_transparency_is_kept_and_the_colours_are_those_without_it(self):
        image = make_ramp("RGBA")
        converted = icc.convert_image(image, SRGB, ADOBE)
        self.assertEqual(
            converted.getchannel("A").tobytes(), image.getchannel("A").tobytes()
        )
        self.assertEqual(
            converted.convert("RGB").tobytes(),
            icc.convert_image(image.convert("RGB"), SRGB, ADOBE).tobytes(),
        )

    def test_the_same_profile_runs_nothing(self):
        image = make_ramp()
        with mock.patch.object(ImageCms, "applyTransform", side_effect=AssertionError):
            same = icc.convert_image(image, SRGB, bytes(SRGB))
        self.assertEqual(same.tobytes(), image.tobytes())
        self.assertIsNot(same, image)

    def test_a_profile_made_at_another_time_is_the_same_profile(self):
        later = SRGB[:24] + b"\x07\xea\0\x0c\0\x1b\0\1\0\2\0\3" + SRGB[36:]
        self.assertNotEqual(later, SRGB)
        self.assertTrue(icc.is_same_profile(SRGB, later))
        self.assertFalse(icc.is_same_profile(SRGB, ADOBE))
        image = make_ramp()
        with mock.patch.object(ImageCms, "applyTransform", side_effect=AssertionError):
            same = icc.convert_image(image, SRGB, later)
        self.assertEqual((same.tobytes(), same.info["icc_profile"]), (image.tobytes(), later))

    def test_a_grey_picture_stays_grey(self):
        image = make_ramp("L")
        converted = icc.convert_image(image, SRGB, GREY)
        self.assertEqual(converted.mode, "L")
        self.assertLess(converted.getpixel((20, 5)), 256)
        neutral = icc.convert_image(image.convert("RGB"), SRGB, make_rgb_profile(gamma=2.2))
        for grey, rgb in zip(converted.getdata(), neutral.getdata()):
            self.assertLessEqual(abs(grey - rgb[0]), 1)

    def test_value_error_contract(self):
        image = make_ramp()
        bad = (
            (image, SRGB, GREY, "perceptual"), (image, GREY, SRGB, "perceptual"),
            (make_ramp("L"), SRGB, ADOBE, "perceptual"), (image, b"junk", ADOBE, "perceptual"),
            (image, SRGB, b"", "perceptual"), (image.convert("CMYK"), SRGB, ADOBE, "perceptual"),
            (image, SRGB, ADOBE, "vivid"), (image, SRGB, ADOBE, None), (image, SRGB, ADOBE, []),
        )
        for index, args in enumerate(bad):
            with self.subTest(index=index), self.assertRaises(ValueError):
                icc.convert_image(*args)

    def test_black_point_compensation_is_only_on_for_the_relative_intent(self):
        flags = {intent: values[2] for intent, values in icc.INTENTS.items()}
        self.assertEqual(flags, {"perceptual": 0, "relative_bpc": 0x2000, "saturation": 0, "absolute": 0})
        self.assertEqual(
            [values[1] for values in icc.INTENTS.values()],
            [int(ImageCms.Intent[name]) for name in (
                "PERCEPTUAL", "RELATIVE_COLORIMETRIC", "SATURATION", "ABSOLUTE_COLORIMETRIC"
            )],
        )


class RecipeColourTests(ScratchCase):
    #: Hashes made by the code before issue #108 (main at 892c66d).
    OLD_HASHES = (
        (Recipe(), "5cd7e61bae959618"),
        (Recipe(ops=[{**LEVELS, "mid": 1.4}], app="x"), "bd82beb563dd7c48"),
    )

    def test_a_recipe_without_colour_settings_is_written_as_before(self):
        for recipe, digest in self.OLD_HASHES:
            with self.subTest(digest=digest):
                self.assertNotIn("colour", recipe.to_dict())
                self.assertEqual(recipe_hash(recipe)[:16], digest)
        spelled_out = Recipe(colour=dict(recipes.DEFAULT_COLOUR))
        self.assertEqual(spelled_out, Recipe())
        self.assertNotIn("colour", spelled_out.to_dict())

    def test_only_what_differs_is_written_and_it_round_trips(self):
        for colour in ({"working": "adobe_rgb"}, {"intent": "saturation"}, ADOBE_COLOUR):
            with self.subTest(colour=colour):
                recipe = Recipe(ops=[LEVELS], colour=colour)
                self.assertEqual(recipe.to_dict()["colour"], colour)
                path = recipes.save(recipe, self.tmp / "r.json")
                self.assertEqual(recipes.load(path), recipe)
                self.assertNotEqual(recipe_hash(recipe), recipe_hash(Recipe(ops=[LEVELS])))

    def test_a_malformed_block_is_refused(self):
        for bad in (
            None, "adobe_rgb", {"working": "cmyk"}, {"working": None}, {"working": []},
            {"intent": "vivid"}, {"intent": None}, {"gamut": 1},
        ):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError) as caught:
                    Recipe.from_dict({"schema": recipes.SCHEMA, "ops": [], "colour": bad})
                self.assertNotIsInstance(caught.exception, NewerRecipeError)

    def test_what_a_later_version_will_write_is_kept_not_called_damaged(self):
        picture = self.save(make_ramp())
        for colour in ({"working": "prophoto"}, {"input": "scanner.icc"}):
            with self.subTest(colour=colour):
                with self.assertRaises(NewerRecipeError):
                    Recipe(colour=colour)
                with self.assertRaises(ValueError) as caught:  # damage outranks it
                    Recipe(colour=colour, app=5)
                self.assertNotIsInstance(caught.exception, NewerRecipeError)
                sidecar = recipes.sidecar_path(picture)
                document = {**Recipe(source=recipes.source_from_file(picture)).to_dict(), "colour": colour}
                sidecar.write_text(json.dumps(document), encoding="utf-8")
                self.assertEqual(recipes.load_sidecar(picture)["status"], "newer")
                before = sidecar.read_bytes()
                saved = edit_io.save_edit(picture, Recipe(ops=[LEVELS]))
                self.assertTrue(saved["ok"], saved["message"])
                self.assertEqual(Path(saved["backup"]).read_bytes(), before)

    def test_every_tool_that_rebuilds_a_recipe_keeps_the_colour_settings(self):
        recipe = Recipe(ops=[LEVELS], colour=ADOBE_COLOUR)
        rebuilt = {
            "with_ops": recipe.with_ops([SATURATION]),
            "merge_ops": recipe_edit.merge_ops(recipe, [SATURATION]),
            "with_extra_ops": recipes.with_extra_ops(recipe, [SATURATION]),
            "history": recipe_edit.RecipeHistory(recipe).current,
        }
        picture = self.save(make_ramp())
        saved = edit_io.save_edit(picture, recipe)
        rebuilt["save_edit"] = recipes.load(saved["sidecar"])
        for name, result in rebuilt.items():
            with self.subTest(name=name):
                self.assertEqual(result.colour, recipe.colour)
        self.assertTrue(callable(auto.apply_to_recipe))

    def test_no_code_copies_a_recipe_without_its_colour_settings(self):
        """A ``Recipe(output=other.output, ...)`` must pass ``colour`` too."""
        forgotten = []
        for path in sorted((REPO_ROOT / "studio").rglob("*.py")):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if not isinstance(node, ast.Call):
                    continue
                name = getattr(node.func, "attr", getattr(node.func, "id", ""))
                keywords = {keyword.arg for keyword in node.keywords}
                if name == "Recipe" and "output" in keywords and "colour" not in keywords:
                    forgotten.append(f"{path.relative_to(REPO_ROOT)}:{node.lineno}")
        self.assertEqual(forgotten, [])


class RenderFileTests(ScratchCase):
    def render(self, source, recipe, depth="8"):
        out = self.tmp / "out.tiff"
        before = Path(source).read_bytes()
        result = render_file(source, recipe, out, depth=depth)
        self.assertTrue(result["success"], result["error"])
        self.assertEqual(Path(source).read_bytes(), before)
        self.assertTrue(result["input_unchanged"])
        image, profile = self.read(out)
        return result, image, profile

    def test_nothing_asked_changes_nothing(self):
        source = self.save(make_ramp(), dpi=(300, 300))
        with mock.patch.object(icc, "convert_image", side_effect=AssertionError):
            result, image, profile = self.render(source, Recipe(ops=[LEVELS]))
        self.assertIsNone(result["colour"])
        self.assertIsNone(profile)
        plain = io.BytesIO()
        render(make_ramp(), Recipe(ops=[LEVELS]))[0].save(
            plain, format="TIFF", dpi=(300, 300),
            description=recipes.image_description(Recipe(ops=[LEVELS])),
        )
        self.assertEqual((self.tmp / "out.tiff").read_bytes(), plain.getvalue())

    def test_the_output_profile_matches_the_converted_pixels(self):
        source = self.save(make_ramp())
        recipe = Recipe(ops=[LEVELS], output={"icc": "adobe_rgb"})
        result, image, profile = self.render(source, recipe)
        rendered = render(make_ramp(), recipe)[0]
        self.assertEqual(profile, ADOBE)
        self.assertEqual(image.tobytes(), icc.convert_image(rendered, SRGB, ADOBE).tobytes())
        colour = result["colour"]
        self.assertTrue(colour["converted"])
        self.assertEqual((colour["intent"], colour["skip_reason"]), ("relative_bpc", None))
        self.assertEqual(colour["source_profile"]["origin"], "assumed")
        self.assertEqual(colour["target_profile"]["choice"], "adobe_rgb")
        self.assertIsNone(result["error"])

    def test_a_working_space_says_what_the_numbers_mean(self):
        source = self.save(make_ramp())
        rendered = render(make_ramp(), Recipe(ops=[LEVELS]))[0]
        only = Recipe(ops=[LEVELS], colour=ADOBE_COLOUR)
        result, image, profile = self.render(source, only)
        self.assertEqual((image.tobytes(), profile), (rendered.tobytes(), ADOBE))
        self.assertFalse(result["colour"]["converted"])
        same = Recipe(ops=[LEVELS], colour=ADOBE_COLOUR, output={"icc": "adobe_rgb"})
        _result, image, profile = self.render(source, same)
        self.assertEqual((image.tobytes(), profile), (rendered.tobytes(), ADOBE))
        to_srgb = Recipe(ops=[LEVELS], colour=ADOBE_COLOUR, output={"icc": "srgb"})
        result, image, profile = self.render(source, to_srgb)
        self.assertEqual(profile, SRGB)
        self.assertEqual(
            image.tobytes(), icc.convert_image(rendered, ADOBE, SRGB, "perceptual").tobytes()
        )
        self.assertEqual(result["colour"]["source_profile"]["origin"], "working")

    def test_the_sources_own_profile_stays_whatever_tool_ran(self):
        source = self.save(make_ramp(), icc_profile=ADOBE)
        for ops in ([], [LEVELS], [SATURATION], [LEVELS, SATURATION]):
            with self.subTest(ops=[op["op"] for op in ops]):
                result, image, profile = self.render(source, Recipe(ops=ops))
                self.assertEqual(profile, ADOBE)
                self.assertIsNone(result["colour"])
                self.assertEqual(
                    image.tobytes(), render(make_ramp(), Recipe(ops=ops))[0].tobytes()
                )
        result, image, profile = self.render(
            source, Recipe(ops=[SATURATION], output={"icc": "srgb"})
        )
        self.assertEqual(profile, SRGB)
        self.assertEqual(result["colour"]["source_profile"]["origin"], "embedded")
        self.assertTrue(result["colour"]["converted"])

    def test_a_grey_picture_never_gets_a_colour_profile(self):
        wanted = {"output": {"icc": "adobe_rgb"}, "colour": ADOBE_COLOUR}
        grey = self.save(make_ramp("L"), "grey.tiff")
        colour = self.save(make_ramp(), "colour.tiff", icc_profile=ADOBE)
        rendered = render(make_ramp("L"), Recipe(ops=[LEVELS]))[0].tobytes()
        for settings in ({}, wanted):
            with self.subTest(settings=bool(settings)):
                result, image, profile = self.render(grey, Recipe(ops=[LEVELS], **settings))
                self.assertEqual((image.mode, image.tobytes(), profile), ("L", rendered, None))
                self.assertIsNone(result["error"])
                if settings:
                    self.assertIn("greyscale", result["colour"]["skip_reason"])
        # A 16-bit grey file of a colour scan, when the numpy environment is missing.
        with mock.patch("studio.venv_worker.request", side_effect=RuntimeError("no venv")):
            for settings in ({}, wanted):
                with self.subTest(deep=True, settings=bool(settings)):
                    result, image, profile = self.render(colour, Recipe(**settings), "16")
                    self.assertEqual((image.mode, profile), ("L", None))
                    self.assertEqual(image.tobytes(), make_ramp().convert("L").tobytes())
                    self.assertNotIn("greyscale", result["error"])
        # Black and white in a colour file is still a colour file.
        _result, image, profile = self.render(colour, Recipe(ops=[TO_GREY]))
        self.assertEqual((image.mode, profile), ("RGB", ADOBE))

    def test_a_missing_profile_is_named_and_nothing_is_mislabelled(self):
        self.use_profiles(self.tmp / "nowhere")
        source = self.save(make_ramp())
        result, image, profile = self.render(source, Recipe(output={"icc": "adobe_rgb"}))
        self.assertEqual(image.tobytes(), make_ramp().tobytes())
        self.assertTrue(icc.is_same_profile(profile, SRGB))
        self.assertIn("Adobe RGB (1998) was not found", result["error"])
        self.assertFalse(result["colour"]["converted"])
        result, image, profile = self.render(source, Recipe(colour=ADOBE_COLOUR))
        self.assertEqual((image.tobytes(), profile), (make_ramp().tobytes(), None))
        self.assertIn("Adobe RGB (1998) was not found", result["error"])

    def test_without_colour_management_the_file_is_written_and_says_so(self):
        source = self.save(make_ramp(), icc_profile=ADOBE)
        with mock.patch.object(icc, "cms_available", return_value=False):
            icc.profile_space.cache_clear()
            result, image, profile = self.render(source, Recipe(output={"icc": "srgb"}))
            self.assertIn("no colour management", result["error"])
            self.assertEqual((image.tobytes(), profile), (make_ramp().tobytes(), ADOBE))
            result, _image, profile = self.render(source, Recipe(ops=[SATURATION]))
            self.assertEqual((result["error"], profile), (None, ADOBE))

    def test_a_deep_file_is_not_converted_and_falls_back_with_the_reason(self):
        source = self.save(make_ramp())
        with mock.patch("studio.venv_worker.request", side_effect=AssertionError):
            for settings in ({"output": {"icc": "adobe_rgb"}}, {"colour": ADOBE_COLOUR}):
                with self.subTest(settings=settings):
                    result, _image, profile = self.render(source, Recipe(**settings), "48")
                    self.assertEqual((result["backend"], result["bits_per_sample"]), ("pil", 8))
                    self.assertIn("only have 8 bits", result["error"])
                    self.assertEqual(profile, ADOBE)


class ExportTests(ScratchCase):
    def setUp(self):
        super().setUp()
        self.original = self.save(make_ramp(), "scan.tiff")

    def export(self, positive, target=ADOBE, intent="perceptual", choice="adobe_rgb"):
        kept = (self.original.read_bytes(), Path(positive).read_bytes())
        result = export_scan(
            original_path=str(self.original), selected_output_path=str(positive),
            output_dir=str(Path(tempfile.mkdtemp(dir=self.tmp)) / "archive"),
            adapter_results=[], options={"icc_profile": {"choice": choice}},
            icc_profile_bytes=target, convert_intent=intent,
        )
        self.assertTrue(result["success"], result["errors"])
        self.assertEqual((self.original.read_bytes(), Path(positive).read_bytes()), kept)
        self.assertEqual(Path(result["original_path"]).read_bytes(), kept[0])
        manifest = json.loads(Path(result["manifest_path"]).read_text())["selected_positive"]
        self.assertEqual(manifest["sha256"], sha256_file(result["positive_path"]))
        return result, manifest["icc_profile"]

    def test_the_archived_positive_is_converted_and_the_manifest_says_how(self):
        positive = self.save(
            make_ramp(), "positive.tif", compression="tiff_lzw", dpi=(1200, 1200),
            description="made by a test",
        )
        result, entry = self.export(positive)
        image, profile = self.read(result["positive_path"])
        self.assertEqual(profile, ADOBE)
        self.assertEqual(
            image.tobytes(), icc.convert_image(make_ramp(), SRGB, ADOBE, "perceptual").tobytes()
        )
        with Image.open(result["positive_path"]) as archived:
            self.assertEqual(archived.info["compression"], "tiff_lzw")
            self.assertEqual(archived.tag_v2[270], "made by a test")
            self.assertEqual([round(float(v)) for v in archived.info["dpi"]], [1200, 1200])
        self.assertTrue(entry["converted"] and entry["embedded"])
        self.assertEqual(entry["intent"], "perceptual")
        self.assertIsNone(entry["convert_skip_reason"])
        self.assertEqual(entry["source_sha256"], sha256_file(str(positive)))
        self.assertEqual(
            entry["source_profile"], {"origin": "assumed", **icc.describe_profile(SRGB)}
        )
        self.assertEqual(
            entry["target_profile"], {"choice": "adobe_rgb", **icc.describe_profile(ADOBE)}
        )

    def test_the_positives_own_profile_is_where_the_conversion_starts(self):
        positive = self.save(make_ramp(), "positive.tif", icc_profile=ADOBE)
        result, entry = self.export(positive, target=SRGB, choice="srgb")
        image, profile = self.read(result["positive_path"])
        self.assertEqual(profile, SRGB)
        self.assertEqual(
            image.tobytes(), icc.convert_image(make_ramp(), ADOBE, SRGB, "perceptual").tobytes()
        )
        self.assertEqual(entry["source_profile"]["origin"], "embedded")

    def test_the_built_in_srgb_made_a_moment_later_converts_nothing(self):
        self.use_profiles(self.tmp / "nowhere")
        positive = self.save(make_ramp(), "positive.tif")
        later = SRGB[:24] + b"\0" * 12 + SRGB[36:]
        with mock.patch.object(icc, "builtin_srgb_bytes", return_value=later):
            result, entry = self.export(positive, target=SRGB, choice="srgb")
        image, profile = self.read(result["positive_path"])
        self.assertEqual((image.tobytes(), profile), (make_ramp().tobytes(), SRGB))
        self.assertEqual((entry["converted"], entry["embedded"]), (False, True))

    def test_the_default_export_is_the_file_it_always_was(self):
        positive = self.save(make_ramp(), "positive.tif")
        converted, entry = self.export(positive, target=SRGB, intent="relative_bpc", choice="srgb")
        attached, old_entry = self.export(positive, target=SRGB, intent=None, choice="srgb")
        self.assertEqual(
            Path(converted["positive_path"]).read_bytes(),
            Path(attached["positive_path"]).read_bytes(),
        )
        self.assertEqual((entry["converted"], entry["embedded"]), (False, True))
        self.assertEqual(old_entry, {"choice": "srgb", "embedded": True})

    def test_what_cannot_be_converted_is_archived_byte_for_byte_with_the_reason(self):
        cases = (
            (self.save(make_ramp(), "p.jpg", quality=95), "JPEG"),
            (write_rgb16_tiff(self.tmp / "deep.tif"), "16 bits per channel"),
            (self.save(make_ramp("L"), "grey.tif"), "greyscale"),
            (self.save(make_ramp(), "jpeg.tif", compression="jpeg"), "compression"),
        )
        for positive, reason in cases:
            with self.subTest(name=positive.name):
                result, entry = self.export(positive)
                self.assertEqual(
                    Path(result["positive_path"]).read_bytes(), positive.read_bytes()
                )
                self.assertFalse(entry["converted"] or entry["embedded"])
                self.assertIn(reason, entry["convert_skip_reason"])
                self.assertEqual(result["icc_skip_reason"], entry["convert_skip_reason"])

    def test_without_colour_management_nothing_is_converted_or_tagged(self):
        positive = self.save(make_ramp(), "positive.tif")
        with mock.patch.object(icc, "cms_available", return_value=False):
            result, entry = self.export(positive)
        self.assertEqual(Path(result["positive_path"]).read_bytes(), positive.read_bytes())
        self.assertIn("no colour management", entry["convert_skip_reason"])
        self.assertFalse(entry["converted"] or entry["embedded"])

    def test_a_failed_conversion_leaves_the_copy_alone_and_is_reported(self):
        positive = self.save(make_ramp(), "positive.tif")
        with mock.patch.object(icc, "convert_image", side_effect=ValueError("no way back")):
            result, entry = self.export(positive)
        self.assertEqual(Path(result["positive_path"]).read_bytes(), positive.read_bytes())
        self.assertIn("no way back", " ".join(result["errors"]))
        self.assertFalse(entry["converted"] or entry["embedded"])
        self.assertEqual([p.name for p in Path(result["positive_path"]).parent.glob("*tmp*")], [])

    def test_an_unknown_intent_is_refused_before_anything_is_written(self):
        out = self.tmp / "archive"
        result = export_scan(
            original_path=str(self.original), output_dir=str(out), convert_intent="vivid"
        )
        self.assertFalse(result["success"])
        self.assertIn("vivid", result["errors"][0])
        self.assertFalse(out.exists())


if __name__ == "__main__":
    unittest.main()
