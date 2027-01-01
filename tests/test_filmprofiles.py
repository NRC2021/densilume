"""Issues #52, #91 and #93 — film stock profiles (studio/filmprofiles).

Headless and scanner-free. Covers the Block A contract: the 8
creative profiles with unique ids and the honest "not manufacturer data" note
on every entry, deep-copy isolation for list_profiles/get_profile,
KeyError on unknown ids, and apply_profile semantics — strength 0.0
is a plain copy, strength 1.0 visibly changes pixels, partial
strength blends. Inputs are never mutated or closed and a real TIFF
on disk stays byte-identical (originals are sacred).

Issue #91 moved the eight looks from code to files:
``MigrationGoldenTests`` compares every one, at several strengths, with a
frozen copy of the table and the drawing code they came from.

Issue #93 adds a ninth look, ``Kodachrome``, for slides:
``KodachromeLookTests`` checks that it loads as a look (it works on the
positive picture, never as a negative conversion), carries the honesty
note and the calibration-target line, brings a blue-cast grey back to
neutral, is in the user manual, and leaves the eight other files
byte-for-byte as they were.

Issue: https://github.com/NRC2021/densilume/issues/52
Issue: https://github.com/NRC2021/densilume/issues/91
Issue: https://github.com/NRC2021/densilume/issues/93

Run from the repo root:

    python3 -m unittest tests.test_filmprofiles -v
"""

import hashlib
import os
import sys
import tempfile
import unittest
from pathlib import Path

from PIL import Image

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import studio.filmprofiles as filmprofiles
from studio import adjust, ops, profile_files, profile_schema
from studio.recipe import Recipe

_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None

EXPECTED_IDS = {
    "portra-400",
    "portra-800",
    "ektar-100",
    "gold-200",
    "ultramax-400",
    "hp5-plus",
    "tri-x-400",
    "delta-400",
}


def make_scratch_dir():
    """A private throwaway directory for one test."""
    return Path(
        tempfile.mkdtemp(prefix="pn-profiles-tests-", dir=_SCRATCH_BASE)
    ).resolve()


def make_test_image(size=(32, 24)):
    """Two-color block image with no pixel at the S-curve pivot."""
    img = Image.new("RGB", size, (200, 100, 50))
    for x in range(size[0] // 2, size[0]):
        for y in range(size[1]):
            img.putpixel((x, y), (60, 90, 140))
    return img


class ProfileCatalogTests(unittest.TestCase):
    def test_unique_expected_ids(self):
        ids = [profile["id"] for profile in filmprofiles.PROFILES]
        self.assertEqual(len(ids), 9)
        self.assertEqual(len(set(ids)), 9)
        self.assertEqual(set(ids), EXPECTED_IDS | {KODACHROME})

    def test_profile_fields_in_range(self):
        for profile in filmprofiles.PROFILES:
            self.assertEqual(
                set(profile),
                {"id", "name", "kind", "base_rgb", "contrast", "warmth", "note"},
            )
            self.assertIn(profile["kind"], ("color", "bw"))
            base = profile["base_rgb"]
            self.assertEqual(len(base), 3)
            for channel in base:
                self.assertIsInstance(channel, int)
                self.assertGreaterEqual(channel, 0)
                self.assertLessEqual(channel, 255)
            self.assertNotEqual(base, (0, 0, 0))
            self.assertGreaterEqual(profile["contrast"], 0.5)
            self.assertLessEqual(profile["contrast"], 2.0)
            self.assertGreaterEqual(profile["warmth"], -1.0)
            self.assertLessEqual(profile["warmth"], 1.0)
            self.assertIn("not manufacturer data", profile["note"])
            self.assertTrue(profile["note"].startswith(filmprofiles.NOTE))
            if profile["id"] in EXPECTED_IDS:
                # A creative look; the #93 slide look adds no contrast.
                self.assertNotEqual(profile["contrast"], 1.0)
                self.assertEqual(profile["note"], filmprofiles.NOTE)

    def test_list_profiles_returns_deep_copies(self):
        copies = filmprofiles.list_profiles()
        self.assertEqual(copies, filmprofiles.PROFILES)
        copies[0]["contrast"] = 99.0
        copies[0]["note"] = "tampered"
        copies[0]["id"] = "tampered"
        self.assertNotEqual(filmprofiles.PROFILES[0]["contrast"], 99.0)
        self.assertNotEqual(filmprofiles.PROFILES[0]["note"], "tampered")
        self.assertEqual(filmprofiles.PROFILES[0]["id"], "portra-400")

    def test_get_profile_returns_copy_and_raises_on_unknown(self):
        profile = filmprofiles.get_profile("portra-400")
        self.assertEqual(profile["id"], "portra-400")
        profile["warmth"] = 99.0
        self.assertNotEqual(filmprofiles.PROFILES[0]["warmth"], 99.0)
        with self.assertRaises(KeyError) as ctx:
            filmprofiles.get_profile("not-a-stock")
        message = str(ctx.exception)
        self.assertIn("unknown film profile", message)
        self.assertIn("portra-400", message)


class ApplyProfileTests(unittest.TestCase):
    def test_strength_zero_is_plain_copy_for_every_profile(self):
        img = make_test_image()
        before = img.tobytes()
        for profile_id in EXPECTED_IDS:
            out = filmprofiles.apply_profile(img, profile_id, 0.0)
            self.assertIsNot(out, img, profile_id)
            self.assertEqual(out.mode, img.mode, profile_id)
            self.assertEqual(out.tobytes(), before, profile_id)
        self.assertEqual(img.tobytes(), before)

    def test_strength_zero_returns_rgba_as_rgb_like_strength_one(self):
        """Issue #209: strength 0 returns the same mode as strength 1.

        An RGBA input used to come back RGBA at 0 and RGB at every
        other strength. At 0 the pixels are the input's, alpha dropped.
        """
        img = make_test_image().convert("RGBA")
        img.putpixel((3, 3), (10, 20, 30, 40))
        before = img.tobytes()
        out = filmprofiles.apply_profile(img, "portra-400", 0.0)
        self.assertIsNot(out, img)
        self.assertEqual(out.mode, filmprofiles.apply_profile(img, "portra-400", 1.0).mode)
        self.assertEqual(out.mode, "RGB")
        self.assertEqual(out.tobytes(), img.convert("RGB").tobytes())
        self.assertEqual(img.mode, "RGBA")
        self.assertEqual(img.tobytes(), before)

    def test_strength_one_changes_pixels_for_every_profile(self):
        img = make_test_image()
        before = img.tobytes()
        for profile_id in EXPECTED_IDS:
            out = filmprofiles.apply_profile(img, profile_id, 1.0)
            self.assertIsNot(out, img, profile_id)
            self.assertNotEqual(out.tobytes(), before, profile_id)
        self.assertEqual(img.tobytes(), before)

    def test_partial_strength_blends(self):
        img = make_test_image()
        full = filmprofiles.apply_profile(img, "portra-400", 1.0)
        half = filmprofiles.apply_profile(img, "portra-400", 0.5)
        self.assertNotEqual(half.tobytes(), img.tobytes())
        self.assertNotEqual(half.tobytes(), full.tobytes())

    def test_grayscale_mode_preserved(self):
        img = Image.new("L", (16, 16), 137)
        out = filmprofiles.apply_profile(img, "tri-x-400", 1.0)
        self.assertEqual(out.mode, "L")

    def test_input_untouched_in_memory(self):
        img = make_test_image()
        before = img.tobytes()
        for profile_id in EXPECTED_IDS:
            filmprofiles.apply_profile(img, profile_id, 1.0)
        self.assertEqual(img.tobytes(), before)

    def test_source_file_bytes_unchanged(self):
        scratch = make_scratch_dir()
        path = scratch / "scan.tiff"
        img = make_test_image()
        img.save(path, format="TIFF")
        before = path.read_bytes()
        handle = Image.open(path)
        try:
            for profile_id in EXPECTED_IDS:
                filmprofiles.apply_profile(handle, profile_id, 1.0)
            handle.load()  # input object must still be usable
        finally:
            handle.close()  # we close our own handle; modules never do
        self.assertEqual(path.read_bytes(), before)

    def test_rejects_unknown_profile(self):
        img = make_test_image()
        with self.assertRaises(KeyError):
            filmprofiles.apply_profile(img, "not-a-stock", 1.0)

    def test_rejects_invalid_strength(self):
        img = make_test_image()
        for bad in (-0.1, 1.5, "1", None):
            with self.assertRaises(ValueError, msg=bad):
                filmprofiles.apply_profile(img, "portra-400", bad)


#: The catalogue exactly as it was in code before issue #91. Never edit:
#: it is what the files in ``studio/profiles/`` are compared with.
FROZEN_NOTE = "inspired by stock characteristics — not manufacturer data"
FROZEN_LOOKS = (
    ("portra-400", "Portra 400", "color", (232, 206, 190), 0.90, 0.35),
    ("portra-800", "Portra 800", "color", (234, 202, 182), 0.85, 0.45),
    ("ektar-100", "Ektar 100", "color", (226, 218, 210), 1.30, -0.15),
    ("gold-200", "Gold 200", "color", (238, 212, 172), 1.10, 0.50),
    ("ultramax-400", "UltraMax 400", "color", (234, 210, 180), 1.15, 0.35),
    ("hp5-plus", "HP5 Plus", "bw", (224, 221, 216), 1.15, 0.10),
    ("tri-x-400", "Tri-X 400", "bw", (228, 220, 208), 1.30, 0.15),
    ("delta-400", "Delta 400", "bw", (222, 223, 225), 1.10, -0.10),
)


def frozen_apply(image, look, strength):
    """``apply_profile`` as it was before issue #91, on one frozen entry."""
    _id, _name, _kind, base_rgb, contrast, warmth = look
    to_luma = image.mode == "L"
    rgb = image if image.mode == "RGB" else image.convert("RGB")

    def table(function):
        return [min(255, max(0, int(round(function(v))))) for v in range(256)]

    luma = 0.299 * base_rgb[0] + 0.587 * base_rgb[1] + 0.114 * base_rgb[2]
    full = adjust.apply_white_balance(rgb, tuple(luma / base for base in base_rgb))
    steep = table(lambda v: 127.5 + (v - 127.5) * contrast)
    full = Image.merge("RGB", [band.point(steep) for band in full.split()])
    shifts = (16.0 * warmth, 4.0 * warmth, -16.0 * warmth)
    full = Image.merge(
        "RGB",
        [
            band.point(table(lambda v, shift=shift: v + shift))
            for band, shift in zip(full.split(), shifts)
        ],
    )
    out = Image.blend(rgb, full, strength)
    return out.convert("L") if to_luma else out


class MigrationGoldenTests(unittest.TestCase):
    """#91: the looks read from files are the looks that were in code."""

    def test_the_catalogue_is_unchanged_and_in_the_same_order(self):
        # The eight come first and are unchanged; #93's look follows them.
        self.assertEqual(
            filmprofiles.list_profiles()[: len(FROZEN_LOOKS)],
            [
                {
                    "id": profile_id, "name": name, "kind": kind, "base_rgb": base,
                    "contrast": contrast, "warmth": warmth, "note": FROZEN_NOTE,
                }
                for profile_id, name, kind, base, contrast, warmth in FROZEN_LOOKS
            ],
        )

    def test_every_look_renders_byte_identically(self):
        color = Image.new("RGB", (256, 3))
        color.putdata(
            [(x, 255 - x, (x * 7) % 256) for x in range(256)]
            + [(x, x, x) for x in range(256)]
            + [((x * 3) % 256, x, 255 - x) for x in range(256)]
        )
        for image in (color, color.convert("L"), color.convert("RGBA")):
            for look in FROZEN_LOOKS:
                for strength in (0.333, 0.6, 1.0):
                    with self.subTest(look=look[0], mode=image.mode, strength=strength):
                        got = filmprofiles.apply_profile(image, look[0], strength)
                        want = frozen_apply(image, look, strength)
                        self.assertEqual(got.mode, want.mode)
                        self.assertEqual(got.tobytes(), want.tobytes())


# --- issue #93: the Kodachrome slide look ----------------------------------

KODACHROME = "kodachrome"

#: The typical cast: what a grey that should read (206, 206, 206) reads on a
#: Kodachrome slide scan, blue about 12 % high and red about 5 % low. Neither
#: the issue nor its question notes give numbers and no real slide was
#: measured, so these are set by hand from the published description (a
#: blue cast; the parity plan's section 2.2). The look is their inverse.
TYPICAL_CAST = (196, 206, 230)

#: How far apart the channels of a corrected grey may be: 8-bit rounding of
#: the cast and of the correction, one level each.
NEUTRAL_TOLERANCE = 2

#: How far a corrected grey's brightness (Rec. 601 luma) may move: the look
#: adds no brightness and no contrast.
LUMA_TOLERANCE = 1.0

#: The calibration-target line River asked for (2026-12-28), and the
#: whole note: the honesty note every look carries, then that line.
CALIBRATION_LINE = "A calibration target is the measured route."
KODACHROME_NOTE = f"{filmprofiles.NOTE}. {CALIBRATION_LINE}"

#: The eight look files exactly as PR #400 (lr91-dsl 9cc55d4) ships them.
FROZEN_FILE_SHA256 = {
    "01-portra-400.json": "1aa1cd8ae813dab59d25df7102690355c9b8fff04c6d84998dcc13894e407546",
    "02-portra-800.json": "9b646c1a4527005cd4c710716153916879dc2fe499e796fa70790c1981884a2b",
    "03-ektar-100.json": "4e00c07a3c7cf879a9972188aa705bce96d673c5f41ac6045d174a9a40bc5383",
    "04-gold-200.json": "1ef88148e22c5849ad66244679c2193f282af41d9522c6e5cc2ee0c44aed33a7",
    "05-ultramax-400.json": "3bb64409a4a504891ebf6d6c87a06d91a81ca40089dddd582c536f195139f9e3",
    "06-hp5-plus.json": "797dd9a18cae1446ba642005be736b05db9e3e2bc90093e496aba54f0cadbe1a",
    "07-tri-x-400.json": "955040f9b9ea3f29840496708b798dbbd8484de8d55a92230183adc00da4fdaa",
    "08-delta-400.json": "28abfea78a6a7508bf2f093f6b29222121b4b7d54f75398a5d1086392fe2a019",
}
KODACHROME_FILE = "09-kodachrome.json"


def luma(pixel):
    red, green, blue = pixel
    return 0.299 * red + 0.587 * green + 0.114 * blue


def cast_grey(level):
    """A grey of ``level`` as a Kodachrome scan shows it (:data:`TYPICAL_CAST`)."""
    return tuple(int(round(level * channel / TYPICAL_CAST[1])) for channel in TYPICAL_CAST)


class KodachromeLookTests(unittest.TestCase):
    """#93: one look for Kodachrome slides that only takes out the blue cast."""

    def shipped(self):
        return {profile["id"]: profile for profile in profile_files.load_shipped_profiles()}

    def test_it_loads_as_a_look_on_the_positive_picture(self):
        profile = self.shipped()[KODACHROME]
        self.assertEqual(profile["kind"], profile_schema.KIND_LOOK)
        self.assertEqual(profile["name"], "Kodachrome")
        self.assertEqual(profile["contributor"], "Lumenosity")
        # In the Film profile list, after the eight.
        self.assertEqual(filmprofiles.PROFILES[-1]["id"], KODACHROME)
        self.assertEqual(filmprofiles.get_profile(KODACHROME)["kind"], "color")
        # Using it sets the film look, never the negative conversion ...
        (step,) = profile_files.get_profile_ops(profile)
        self.assertEqual(step["op"], "film_look")
        # ... so a slide's recipe (no conversion) takes it and renders it.
        slide = Recipe(
            ops=[step],
            source={
                "path": "slide.tif", "sha256": "0" * 64, "size": [4, 4],
                "kind": "positive",
            },
        )
        self.assertEqual(slide.ops[0]["profile"], KODACHROME)  # validated
        image = Image.new("RGB", (4, 4), cast_grey(120))
        out, _steps = ops.apply_ops(image, slide.ops)
        red, green, blue = out.getpixel((0, 0))
        self.assertLessEqual(max(red, green, blue) - min(red, green, blue), NEUTRAL_TOLERANCE)

    def test_it_carries_the_honesty_note_and_the_calibration_line(self):
        note = self.shipped()[KODACHROME]["note"]
        self.assertEqual(note, KODACHROME_NOTE)
        self.assertTrue(note.startswith(filmprofiles.NOTE), note)
        self.assertTrue(note.endswith(CALIBRATION_LINE), note)
        self.assertEqual(filmprofiles.get_profile(KODACHROME)["note"], note)
        text = (profile_schema.shipped_profiles_dir() / KODACHROME_FILE).read_text(
            encoding="utf-8"
        ).casefold()
        for word in ("mode", "official", "measured from", "accurate"):
            with self.subTest(word=word):
                self.assertNotIn(word, text)

    def test_a_blue_cast_grey_comes_back_to_neutral_at_its_own_brightness(self):
        look = filmprofiles.get_profile(KODACHROME)
        # No extra character: no added contrast and no warmth shift.
        self.assertEqual((look["contrast"], look["warmth"]), (1.0, 0.0))
        for level in range(30, 221, 10):  # dark to light; no cast channel clips
            patch = cast_grey(level)
            with self.subTest(level=level, patch=patch):
                self.assertGreater(patch[2] - patch[0], NEUTRAL_TOLERANCE)  # really cast
                image = Image.new("RGB", (3, 3), patch)
                out = filmprofiles.apply_profile(image, KODACHROME, 1.0)
                pixel = out.getpixel((1, 1))
                self.assertLessEqual(max(pixel) - min(pixel), NEUTRAL_TOLERANCE)
                self.assertLessEqual(abs(luma(pixel) - luma(patch)), LUMA_TOLERANCE)
                self.assertEqual(image.getpixel((1, 1)), patch)  # input untouched

    def test_the_brightest_areas_turn_slightly_cream_as_the_manual_says(self):
        # Above a grey of about 230 the scan's blue is already at 255, so too
        # little of it is left to balance (Luz's review of PR #436).
        def corrected(patch):
            image = Image.new("RGB", (1, 1), patch)
            return filmprofiles.apply_profile(image, KODACHROME, 1.0).getpixel((0, 0))

        self.assertEqual(corrected(cast_grey(230)[:2] + (255,)), (230, 230, 228))
        self.assertEqual(corrected(cast_grey(240)[:2] + (255,)), (239, 240, 228))
        self.assertEqual(corrected((255, 255, 255)), (255, 255, 228))

    def test_a_corrected_grey_stays_neutral_and_a_grey_without_the_cast_turns_warm(self):
        # Once neutral, a grey stays neutral: after taking out the cast, the
        # look's own contrast and warmth leave every grey level as it is.
        look = filmprofiles.get_profile(KODACHROME)
        grey = Image.new("RGB", (256, 1))
        grey.putdata([(v, v, v) for v in range(256)])
        without_cast = {**look, "base_rgb": (206, 206, 206)}
        self.assertEqual(filmprofiles.apply_look(grey, without_cast).tobytes(), grey.tobytes())
        # A grey that never had the cast is pushed warm, as the manual says:
        # no single correction can neutralise the cast and leave it alone.
        red, green, blue = filmprofiles.apply_profile(
            Image.new("RGB", (1, 1), (128, 128, 128)), KODACHROME, 1.0
        ).getpixel((0, 0))
        self.assertGreater(red, green)
        self.assertGreater(green, blue)

    def test_the_manual_documents_it(self):
        manual = " ".join(
            (REPO_ROOT / "docs" / "USER_MANUAL.md").read_text(encoding="utf-8").split()
        )
        for quote in (
            "one of nine looks (`None`, Portra 400, Portra 800, Ektar 100, Gold 200, "
            "UltraMax 400, HP5 Plus, Tri-X 400, Delta 400, Kodachrome)",
            "Kodachrome is a starting point for scans of Kodachrome slides.",
            f'"{KODACHROME_NOTE}"',
            "values were set by hand, not measured from real slides",
            "a calibration target made for Kodachrome",
            "it turns the picture warm",
            "The brightest areas can turn slightly cream.",
            "pure white comes out as 255/255/228",
        ):
            with self.subTest(quote=quote):
                self.assertTrue(quote in manual, f"docs/USER_MANUAL.md does not quote {quote!r}")

    def test_the_eight_other_look_files_are_byte_for_byte_unchanged(self):
        folder = profile_schema.shipped_profiles_dir()
        self.assertEqual(
            sorted(path.name for path in folder.glob("*.json")),
            sorted(FROZEN_FILE_SHA256) + [KODACHROME_FILE],
        )
        for name, digest in FROZEN_FILE_SHA256.items():
            with self.subTest(file=name):
                self.assertEqual(
                    hashlib.sha256((folder / name).read_bytes()).hexdigest(), digest
                )


if __name__ == "__main__":
    unittest.main()
