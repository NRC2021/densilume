"""Issues #52 and #91 — film stock profiles (studio/filmprofiles).

Headless and scanner-free. Covers the Block A contract: exactly 8
profiles with unique ids and the honest "not manufacturer data" note
on every entry, deep-copy isolation for list_profiles/get_profile,
KeyError on unknown ids, and apply_profile semantics — strength 0.0
is a plain copy, strength 1.0 visibly changes pixels, partial
strength blends. Inputs are never mutated or closed and a real TIFF
on disk stays byte-identical (originals are sacred).

Issue #91 moved the eight looks from code to files:
``MigrationGoldenTests`` compares every one, at several strengths, with a
frozen copy of the table and the drawing code they came from.

Issue: https://github.com/NRC2021/densilume/issues/52
Issue: https://github.com/NRC2021/densilume/issues/91

Run from the repo root:

    python3 -m unittest tests.test_filmprofiles -v
"""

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
from studio import adjust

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
    def test_eight_unique_expected_ids(self):
        ids = [profile["id"] for profile in filmprofiles.PROFILES]
        self.assertEqual(len(ids), 8)
        self.assertEqual(len(set(ids)), 8)
        self.assertEqual(set(ids), EXPECTED_IDS)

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
            self.assertNotEqual(profile["contrast"], 1.0)
            self.assertGreaterEqual(profile["warmth"], -1.0)
            self.assertLessEqual(profile["warmth"], 1.0)
            self.assertIn("not manufacturer data", profile["note"])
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
        self.assertEqual(
            filmprofiles.list_profiles(),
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


if __name__ == "__main__":
    unittest.main()
