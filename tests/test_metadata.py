"""Issue #116 — metadata editing and embedding (EXIF / XMP), ``studio/metadata.py``.

The acceptance list of #116:

- ``ReadBackTests``: values written on export read back from the exported
  TIFF, the exported JPEG and the XMP sidecar.
- ``OriginalUnchangedTests``: the original scan (and the positive it came
  with) is byte-identical, with an unchanged modification time, before and
  after; the archived copy of the original is byte-identical too.

Also: the capture time is recorded at scan time (the scanner is STUBBED,
never touched), a new scan starts a fresh record, multi-pass and
multi-sample exposures carry it on the merged file (#293 review), pixels never change when metadata is embedded, text EXIF
cannot hold stays in XMP, files that cannot be rewritten losslessly are
left alone, and the ValueError contract. The app's own XMP fields use
the ``lumenosity:`` namespace, at the address agreed on #172.

Issue: https://github.com/NRC2021/densilume/issues/116
Issue: https://github.com/NRC2021/densilume/issues/172

Run from the repo root:

    python3 -m unittest tests.test_metadata -v
"""

import hashlib
import json
import os
import shutil
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from PIL import Image, ImageCms  # noqa: E402

from studio import acquire  # noqa: E402
from studio import metadata  # noqa: E402
from studio.export import export_scan  # noqa: E402
from tests.test_acquire_frames import V550_DEVICE, FakeScannerBackend  # noqa: E402

_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None

FIELDS = {
    "title": "Harbour at dusk",
    "description": "Fishing boats in the harbour.\nTaken from the east pier.",
    "date_taken": "2026-12-01T09:30:00",
    "film_stock": "Kodak Portra 400",
    "camera": "Pentax K1000",
    "lens": "SMC Pentax-M 50mm f/2",
    "roll_frame": "Roll 12, frame 7",
    "photographer": "River Robles",
    "copyright": "(c) 2026 River Robles",
    "notes": "Slightly underexposed; scanned at 2400 dpi.",
}
SCANNED_AT = "2026-12-20T16:45:10+00:00"

#: The namespace of the app's own XMP fields, ``lumenosity:`` (issue #172).
LUMENOSITY_NS = "https://github.com/NRC2021/lumenosity/ns/1.0/"

#: read_xmp refuses an XMP sidecar over 1 MiB (its documented limit).
XMP_LIMIT_BYTES = 1 << 20


def sha256_of(path):
    """The SHA-256 of the file at ``path``, as the manifest records it."""
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def make_scratch_dir():
    return Path(tempfile.mkdtemp(prefix="pn-metadata-", dir=_SCRATCH_BASE)).resolve()


def noise_image(size=(24, 16), mode="RGB"):
    """A deterministic non-flat image, so a changed pixel would show."""
    image = Image.new("RGB", size)
    image.putdata([((x * 7) % 256, (x * 3 + 40) % 256, (x * 11 + 90) % 256) for x in range(size[0] * size[1])])
    return image.convert(mode) if mode != "RGB" else image


def snapshot(*paths):
    return {str(p): (Path(p).read_bytes(), Path(p).stat().st_mtime_ns) for p in paths}


class _Case(unittest.TestCase):
    def setUp(self):
        self.tmp = make_scratch_dir()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.src = self.tmp / "src"
        self.src.mkdir()
        self.out = self.tmp / "archive"
        self.scan = self.src / "scan.tiff"
        noise_image().save(self.scan, format="TIFF", dpi=(2400, 2400))

    def make_positive(self, name="positive.tiff", **save):
        path = self.src / name
        fmt = save.pop("format", "TIFF")
        noise_image().save(path, format=fmt, **save)
        return path

    def export(self, positive=None, metadata_fields=None, **kwargs):
        result = export_scan(
            original_path=str(self.scan),
            selected_output_path=str(positive) if positive else None,
            output_dir=str(self.out),
            metadata=metadata_fields,
            **kwargs,
        )
        self.assertTrue(result["success"], result["errors"])
        manifest = json.loads(Path(result["manifest_path"]).read_text())
        return result, manifest

    @staticmethod
    def pixels(path):
        with Image.open(path) as im:
            return im.mode, im.size, im.tobytes()


class ValuesTests(unittest.TestCase):
    """Fields, dates, the record file."""

    def test_normalise_gives_every_field_and_blanks_become_none(self):
        result = metadata.normalise({"title": "  Hello  ", "notes": "   "})
        self.assertEqual(list(result), list(metadata.FIELDS))
        self.assertEqual((result["title"], result["notes"], result["lens"]), ("Hello", None, None))

    def test_bad_fields_raise_value_error(self):
        for name, bad in (
            ("an unknown field", {"colour": "red"}),
            ("not a dict", ["title"]),
            ("a number", {"title": 5}),
            ("too long", {"title": "x" * (metadata.MAX_FIELD_LENGTH + 1)}),
            ("a control character", {"title": "a\x07b"}),
            ("a new line in a one-line field", {"title": "a\nb"}),
            ("not a date", {"date_taken": "last Tuesday"}),
            ("a day that does not exist", {"date_taken": "2026-02-30"}),
            ("before photography", {"date_taken": "1700-01-01"}),
        ):
            with self.subTest(name):
                with self.assertRaises(ValueError):
                    metadata.normalise(bad)

    def test_a_new_line_is_fine_in_description_and_notes(self):
        result = metadata.normalise({"description": "a\r\nb", "notes": "c\nd"})
        self.assertEqual((result["description"], result["notes"]), ("a\nb", "c\nd"))

    def test_dates_are_normalised(self):
        for given, want in (
            ("2026-12-01", "2026-12-01"),
            ("2026-12-01 09:30", "2026-12-01T09:30:00"),
            ("2026-12-01T09:30:15", "2026-12-01T09:30:15"),
            ("2026:12:01 09:30:15", "2026-12-01T09:30:15"),
            ("  2026-12-01  ", "2026-12-01"),
        ):
            with self.subTest(given):
                self.assertEqual(metadata.parse_date(given), want)

    def test_record_round_trips_through_its_file(self):
        tmp = make_scratch_dir()
        self.addCleanup(shutil.rmtree, tmp, True)
        path = tmp / "r.lumenosity.meta.json"
        metadata.save(metadata.Record(FIELDS, SCANNED_AT), path)
        loaded = metadata.load(path)
        self.assertEqual(loaded.filled(), FIELDS)
        self.assertEqual(loaded.captured_at, SCANNED_AT)

    def test_bad_record_files_and_arguments_raise_value_error(self):
        tmp = make_scratch_dir()
        self.addCleanup(shutil.rmtree, tmp, True)
        path = tmp / "r.json"
        for name, text in (
            ("invalid json", "{bad"),
            ("wrong schema", json.dumps({"schema": "x/9", "fields": {}})),
            ("unknown key", json.dumps({"schema": metadata.SCHEMA, "fields": {}, "mystery": 1})),
            ("unknown field", json.dumps({"schema": metadata.SCHEMA, "fields": {"colour": "x"}})),
            ("not an object", "[1]"),
            ("a time with no zone", json.dumps({"schema": metadata.SCHEMA, "captured_at": "2026-12-20T10:00:00"})),
        ):
            with self.subTest(name):
                path.write_text(text, encoding="utf-8")
                with self.assertRaises(ValueError):
                    metadata.load(path)
        with self.assertRaises(ValueError):
            metadata.save({"title": "x"}, path)
        with self.assertRaises(ValueError):
            metadata.save(metadata.Record(), tmp / "not-json.txt")
        with self.assertRaises(ValueError):
            metadata.Record(captured_at="yesterday")
        with self.assertRaises(ValueError):
            metadata.write_xmp(metadata.Record(), tmp / "x.txt")

    def test_an_adjusted_file_finds_the_capture_record(self):
        names = [p.name for p in metadata.meta_candidates("/x/scan_exposure01_adjusted.tiff")]
        self.assertEqual(
            names,
            [
                "scan_exposure01_adjusted.tiff.lumenosity.meta.json",
                "scan_exposure01.tiff.lumenosity.meta.json",
                "scan_exposure01_capture8.tiff.lumenosity.meta.json",
            ],
        )

    def test_the_record_name_follows_the_settings_file_suffix(self):
        # The record's name is built from the settings file's, so it must
        # strip whatever suffix that file has, not a fixed length: the
        # rename to Lumenosity (#420) changes that suffix.
        with mock.patch.object(metadata.recipe_module, "SIDECAR_SUFFIX", ".lumenosity.json"):
            self.assertEqual(
                metadata.meta_path("/x/a.tiff").name, "a.tiff" + metadata.SIDECAR_SUFFIX
            )
            names = [p.name for p in metadata.meta_candidates("/x/a_adjusted.tiff")]
        self.assertEqual(
            names[:2],
            ["a_adjusted.tiff" + metadata.SIDECAR_SUFFIX, "a.tiff" + metadata.SIDECAR_SUFFIX],
        )

    def test_the_record_carries_lumenosity_names_from_the_start(self):
        # Luz on #293 (2026-12-27): no file carries the record yet, so it
        # takes the new app name now and #420 has nothing to migrate here.
        tmp = make_scratch_dir()
        self.addCleanup(shutil.rmtree, tmp, True)
        path = metadata.meta_path(tmp / "scan.tiff")
        self.assertEqual(path.name, "scan.tiff.lumenosity.meta.json")
        metadata.save(metadata.Record(FIELDS, SCANNED_AT), path)
        self.assertEqual(json.loads(path.read_text())["schema"], "lumenosity.metadata/1")


class ReadBackTests(_Case):
    """Values read back from the exported TIFF/JPEG and from the XMP sidecar."""

    def test_the_exported_tiff_holds_the_values(self):
        positive = self.make_positive()
        result, manifest = self.export(positive, FIELDS)
        archived = Path(result["positive_path"])
        found = metadata.read_embedded(archived)
        self.assertEqual(found["description"], FIELDS["description"])
        self.assertEqual(found["photographer"], FIELDS["photographer"])
        self.assertEqual(found["copyright"], FIELDS["copyright"])
        self.assertEqual(found["date_taken"], "2026-12-01T09:30:00")
        self.assertEqual(manifest["metadata"]["embedded"]["embedded"], True)

    def test_the_exported_jpeg_holds_the_values(self):
        positive = self.make_positive("positive.jpg", format="JPEG", quality=92)
        result, manifest = self.export(positive, FIELDS)
        found = metadata.read_embedded(result["positive_path"])
        self.assertEqual(found["description"], FIELDS["description"])
        self.assertEqual(found["photographer"], FIELDS["photographer"])
        self.assertEqual(found["copyright"], FIELDS["copyright"])
        self.assertEqual(found["date_taken"], "2026-12-01T09:30:00")
        self.assertTrue(manifest["metadata"]["embedded"]["embedded"])

    def test_the_xmp_sidecar_holds_every_field(self):
        positive = self.make_positive()
        result, manifest = self.export(positive, FIELDS)
        for archived in (result["original_path"], result["positive_path"]):
            xmp = Path(archived + ".xmp")
            self.assertTrue(xmp.is_file(), xmp)
            read = metadata.read_xmp(xmp)
            self.assertEqual(read.filled(), FIELDS)
        self.assertEqual(
            sorted(entry["for"] for entry in manifest["metadata"]["xmp"]),
            ["positive.tiff", "scan.tiff"],
        )

    def test_the_xmp_is_standard_enough_to_name_its_fields(self):
        text = metadata.xmp_text(metadata.Record(FIELDS, SCANNED_AT))
        for needle in (
            "<dc:title>", "<dc:description>", "<dc:creator>", "<dc:rights>",
            "<exif:DateTimeOriginal>2026-12-01T09:30:00<", f"<exif:DateTimeDigitized>{SCANNED_AT}<",
            "<tiff:Model>Pentax K1000<", "<aux:Lens>", "<lumenosity:FilmStock>Kodak Portra 400<",
        ):
            self.assertIn(needle, text)
        self.assertTrue(text.startswith("<?xpacket begin="))

    def test_the_exported_xmp_names_its_own_fields_under_lumenosity(self):
        # Issue #172: the app's own XMP fields use its new name, at the
        # address Luz proposed and River said yes to (2026-12-27). Files
        # keep it for good, so the prefix and the address are pinned.
        positive = self.make_positive()
        result, _manifest = self.export(positive, FIELDS)
        for archived in (result["original_path"], result["positive_path"]):
            xmp = Path(archived + ".xmp")
            with self.subTest(xmp.name):
                text = xmp.read_text(encoding="utf-8")
                self.assertIn(f'xmlns:lumenosity="{LUMENOSITY_NS}"', text)
                root = ET.fromstring(xmp.read_bytes())
                for tag, field in (
                    ("FilmStock", "film_stock"), ("RollFrame", "roll_frame"), ("Notes", "notes"),
                ):
                    self.assertIn(f"<lumenosity:{tag}>{FIELDS[field]}</lumenosity:{tag}>", text)
                    node = root.find(f".//{{{LUMENOSITY_NS}}}{tag}")
                    self.assertIsNotNone(node, tag)
                    self.assertEqual(node.text, FIELDS[field])
                self.assertNotIn("densilume", text.lower())
                self.assertEqual(metadata.read_xmp(xmp).filled(), FIELDS)

    def test_the_manifest_records_the_metadata_and_the_scan_time(self):
        positive = self.make_positive()
        metadata.save(metadata.Record({}, SCANNED_AT), metadata.meta_path(self.scan))
        result, manifest = self.export(positive, FIELDS)
        block = manifest["metadata"]
        self.assertEqual(block["fields"], FIELDS)
        self.assertEqual(block["captured_at"], SCANNED_AT)
        self.assertEqual(block["captured_at_note"], "recorded when the scan started")
        self.assertNotEqual(block["captured_at"], manifest["timestamp"])
        # The scan time is in EXIF as DateTimeDigitized, in UTC.
        with Image.open(result["positive_path"]) as im:
            self.assertEqual(im.getexif().get_ifd(0x8769)[36868], "2026:12:20 16:45:10")
        self.assertEqual(
            metadata.read_embedded(result["positive_path"])["scanned_at"], "2026-12-20T16:45:10"
        )
        self.assertEqual(block["record"]["archived_as"], "scan.tiff.lumenosity.meta.json")
        archived = metadata.load(self.out / "scan.tiff.lumenosity.meta.json")
        self.assertEqual((archived.filled(), archived.captured_at), (FIELDS, SCANNED_AT))

    def test_a_record_beside_the_scan_is_used_without_arguments(self):
        positive = self.make_positive()
        metadata.save(metadata.Record(FIELDS, SCANNED_AT), metadata.meta_path(self.scan))
        result, manifest = self.export(positive)
        self.assertEqual(manifest["metadata"]["fields"], FIELDS)
        self.assertEqual(metadata.read_embedded(result["positive_path"])["photographer"], FIELDS["photographer"])

    def test_a_date_without_a_time_reads_back_as_that_date(self):
        positive = self.make_positive()
        result, _ = self.export(positive, {"date_taken": "2026-12-01"})
        self.assertEqual(metadata.read_embedded(result["positive_path"])["date_taken"], "2026-12-01T00:00:00")
        self.assertEqual(
            metadata.read_xmp(result["positive_path"] + ".xmp").fields["date_taken"], "2026-12-01"
        )

    def test_only_the_description_tag_uses_the_title_when_there_is_no_description(self):
        positive = self.make_positive()
        result, _ = self.export(positive, {"title": "Only a title"})
        self.assertEqual(metadata.read_embedded(result["positive_path"])["description"], "Only a title")


class EmbeddingKeepsThePictureTests(_Case):
    """Embedding changes no pixel and drops nothing the file already had."""

    def test_tiff_pixels_resolution_and_profile_survive(self):
        profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
        positive = self.src / "positive.tiff"
        noise_image().save(positive, format="TIFF", dpi=(1200, 1200), icc_profile=profile, compression="tiff_lzw")
        before = self.pixels(positive)
        result, _ = self.export(positive, FIELDS)
        archived = Path(result["positive_path"])
        self.assertEqual(self.pixels(archived), before)
        with Image.open(archived) as im:
            self.assertEqual(im.info["icc_profile"], profile)
            self.assertEqual(tuple(round(v) for v in im.info["dpi"]), (1200, 1200))
            self.assertEqual(im.info["compression"], "tiff_lzw")

    def test_the_icc_profile_embedded_on_export_is_still_there_with_the_metadata(self):
        profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
        positive = self.make_positive()
        entry = {"choice": "srgb", "label": "sRGB", "description": "sRGB", "source": "built-in", "available": True}
        result, manifest = self.export(
            positive, FIELDS, options={"icc_profile": entry}, icc_profile_bytes=profile
        )
        archived = Path(result["positive_path"])
        with Image.open(archived) as im:
            self.assertTrue(im.info.get("icc_profile"))
        self.assertTrue(manifest["selected_positive"]["icc_profile"]["embedded"])
        self.assertEqual(metadata.read_embedded(archived)["photographer"], FIELDS["photographer"])
        self.assertEqual(self.pixels(archived), self.pixels(positive))
        self.assertEqual(manifest["selected_positive"]["sha256"], sha256_of(archived))

    def test_a_compressed_tiff_takes_the_text_tags_and_keeps_the_dates_in_xmp(self):
        for compression in ("tiff_lzw", "tiff_adobe_deflate", "packbits"):
            with self.subTest(compression):
                positive = self.src / f"{compression}.tiff"
                noise_image().save(positive, format="TIFF", compression=compression)
                archive = self.tmp / f"archive-{compression}"
                result = export_scan(
                    original_path=str(self.scan), selected_output_path=str(positive),
                    output_dir=str(archive), metadata=FIELDS,
                )
                self.assertTrue(result["success"], result["errors"])
                archived = Path(result["positive_path"])
                self.assertEqual(self.pixels(archived), self.pixels(positive))
                with Image.open(archived) as im:
                    self.assertEqual(im.info["compression"], compression)
                found = metadata.read_embedded(archived)
                self.assertEqual(found["photographer"], FIELDS["photographer"])
                self.assertEqual(found["copyright"], FIELDS["copyright"])
                self.assertNotIn("date_taken", found)
                manifest = json.loads(Path(result["manifest_path"]).read_text())
                embedded = manifest["metadata"]["embedded"]
                self.assertTrue(embedded["embedded"])
                self.assertIn("XMP", embedded["left_out"]["date_taken"])
                self.assertEqual(metadata.read_xmp(str(archived) + ".xmp").fields["date_taken"], "2026-12-01T09:30:00")

    def test_jpeg_pixels_and_existing_exif_survive_and_the_image_data_is_copied(self):
        positive = self.src / "positive.jpg"
        exif = Image.Exif()
        exif[274] = 6  # Orientation
        exif[271] = "SomeMaker"
        noise_image().save(positive, format="JPEG", quality=90, exif=exif)
        original_bytes = positive.read_bytes()
        result, _ = self.export(positive, FIELDS)
        archived = Path(result["positive_path"])
        self.assertEqual(self.pixels(archived), self.pixels(positive))
        with Image.open(archived) as im:
            kept = im.getexif()
            self.assertEqual((kept[274], kept[271]), (6, "SomeMaker"))
        # The compressed image data (from the start-of-scan marker) is identical.
        sos = original_bytes.rindex(b"\xff\xda")
        self.assertEqual(archived.read_bytes()[-(len(original_bytes) - sos):], original_bytes[sos:])

    def test_an_existing_exif_directory_is_kept(self):
        positive = self.src / "positive.tiff"
        noise_image().save(positive, format="TIFF")
        metadata.embed_metadata(positive, metadata.Record({"lens": "x", "photographer": "First"}, SCANNED_AT))
        with Image.open(positive) as im:
            self.assertEqual(im.getexif()[315], "First")
        again = metadata.embed_metadata(positive, metadata.Record({"date_taken": "2026-01-02"}))
        self.assertTrue(again["success"], again)
        found = metadata.read_embedded(positive)
        self.assertEqual(found["date_taken"], "2026-01-02T00:00:00")
        self.assertEqual(found["scanned_at"], "2026-12-20T16:45:10")  # still there
        self.assertEqual(found["photographer"], "First")

    def test_text_exif_cannot_hold_stays_in_xmp_only(self):
        positive = self.make_positive()
        fields = {"photographer": "José Núñez", "copyright": "(c) 2026 Núñez", "description": "Ok ascii"}
        result, manifest = self.export(positive, fields)
        found = metadata.read_embedded(result["positive_path"])
        self.assertEqual(found, {"description": "Ok ascii"})  # no "?" mojibake
        embedded = manifest["metadata"]["embedded"]
        self.assertEqual(sorted(embedded["left_out"]), ["copyright", "photographer"])
        self.assertIn("XMP", embedded["left_out"]["photographer"])
        read = metadata.read_xmp(result["positive_path"] + ".xmp")
        self.assertEqual((read.fields["photographer"], read.fields["copyright"]), ("José Núñez", "(c) 2026 Núñez"))

    def test_a_file_that_cannot_be_rewritten_losslessly_is_left_alone(self):
        cases = {
            "16-bit": lambda p: Image.new("I;16", (8, 8), 1000).save(p, format="TIFF"),
            "jpeg-compressed tiff": lambda p: noise_image().save(p, format="TIFF", compression="jpeg"),
            "palette": lambda p: noise_image().convert("P").save(p, format="TIFF"),
            "png": lambda p: noise_image().save(p, format="PNG"),
        }
        for name, build in cases.items():
            with self.subTest(name):
                positive = self.src / f"{name.replace(' ', '_')}.tif" if name != "png" else self.src / "p.png"
                build(positive)
                archive = self.tmp / f"archive-{name.replace(' ', '_')}"
                result = export_scan(
                    original_path=str(self.scan),
                    selected_output_path=str(positive),
                    output_dir=str(archive),
                    metadata=FIELDS,
                )
                self.assertTrue(result["success"], result["errors"])
                archived = Path(result["positive_path"])
                self.assertEqual(archived.read_bytes(), positive.read_bytes())  # untouched
                manifest = json.loads(Path(result["manifest_path"]).read_text())
                embedded = manifest["metadata"]["embedded"]
                self.assertFalse(embedded["embedded"])
                self.assertTrue(embedded["skip_reason"])
                # The values are not lost: the XMP sidecar has them all.
                self.assertEqual(metadata.read_xmp(str(archived) + ".xmp").filled(), FIELDS)
                self.assertEqual(manifest["selected_positive"]["sha256"], sha256_of(archived))

    def test_the_manifest_checksum_is_of_the_final_embedded_file(self):
        positive = self.make_positive()
        result, manifest = self.export(positive, FIELDS)
        self.assertEqual(manifest["selected_positive"]["sha256"], sha256_of(result["positive_path"]))
        self.assertEqual(manifest["metadata"]["embedded"]["sha256"], sha256_of(result["positive_path"]))

    def test_embedding_leaves_no_temporary_file(self):
        positive = self.make_positive()
        self.export(positive, FIELDS)
        self.assertEqual([p.name for p in self.out.glob("*tmp*")], [])


class OriginalUnchangedTests(_Case):
    """The original is unchanged."""

    def test_the_original_and_the_positive_are_untouched_and_the_copy_is_identical(self):
        positive = self.make_positive()
        metadata.save(metadata.Record({"title": "x"}, SCANNED_AT), metadata.meta_path(self.scan))
        before = snapshot(self.scan, positive, metadata.meta_path(self.scan))
        listing = sorted(p.name for p in self.src.iterdir())

        result, _ = self.export(positive, FIELDS)

        self.assertEqual(snapshot(self.scan, positive, metadata.meta_path(self.scan)), before)
        self.assertEqual(sorted(p.name for p in self.src.iterdir()), listing)  # nothing new beside it
        self.assertEqual(Path(result["original_path"]).read_bytes(), self.scan.read_bytes())

    def test_a_jpeg_original_is_copied_unchanged_too(self):
        jpeg = self.src / "scan.jpg"
        noise_image().save(jpeg, format="JPEG")
        before = snapshot(jpeg)
        result = export_scan(original_path=str(jpeg), output_dir=str(self.out), metadata=FIELDS)
        self.assertTrue(result["success"], result["errors"])
        self.assertEqual(snapshot(jpeg), before)
        self.assertEqual(Path(result["original_path"]).read_bytes(), jpeg.read_bytes())
        self.assertTrue((self.out / "scan.jpg.xmp").is_file())

    def test_an_export_with_no_metadata_writes_exactly_what_it_did_before(self):
        positive = self.make_positive()
        result, manifest = self.export(positive)
        self.assertIsNone(manifest["metadata"])
        self.assertEqual(
            sorted(p.name for p in self.out.iterdir()),
            ["export_manifest.json", "positive.tiff", "scan.tiff"],
        )
        self.assertEqual(Path(result["positive_path"]).read_bytes(), positive.read_bytes())

    def test_an_unreadable_record_is_noted_and_left_alone(self):
        positive = self.make_positive()
        record = metadata.meta_path(self.scan)
        record.write_text("{bad", encoding="utf-8")
        before = snapshot(record)
        result, manifest = self.export(positive)
        self.assertEqual(manifest["metadata"]["status"], "unreadable")
        self.assertIn("not archived", manifest["metadata"]["note"])
        self.assertEqual(snapshot(record), before)
        self.assertEqual(Path(result["positive_path"]).read_bytes(), positive.read_bytes())

    def test_bad_metadata_given_at_export_is_reported_and_the_archive_still_made(self):
        positive = self.make_positive()
        result = export_scan(
            original_path=str(self.scan), selected_output_path=str(positive),
            output_dir=str(self.out), metadata={"date_taken": "never"},
        )
        self.assertTrue(result["success"])
        self.assertTrue(any("Metadata could not be archived" in e for e in result["errors"]))
        self.assertEqual(Path(result["positive_path"]).read_bytes(), positive.read_bytes())
        self.assertEqual(sorted(p.name for p in self.out.iterdir()), ["export_manifest.json", "positive.tiff", "scan.tiff"])

    def test_export_time_fields_replace_the_record_fields_but_keep_the_scan_time(self):
        positive = self.make_positive()
        metadata.save(metadata.Record({"title": "Old"}, SCANNED_AT), metadata.meta_path(self.scan))
        _, manifest = self.export(positive, {"title": "New"})
        self.assertEqual(manifest["metadata"]["fields"], {"title": "New"})
        self.assertEqual(manifest["metadata"]["captured_at"], SCANNED_AT)


class ScanTimeTests(unittest.TestCase):
    """The capture time is recorded at scan time (the scanner is stubbed)."""

    def setUp(self):
        self.tmp = make_scratch_dir()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.backend = FakeScannerBackend()
        patcher = mock.patch("studio.acquire.subprocess.run", new=self.backend.run)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_a_scan_records_when_it_happened_beside_the_scan(self):
        out = self.tmp / "roll_001.tiff"
        with mock.patch.object(metadata, "now_utc", return_value=SCANNED_AT):
            result = acquire.scan_8bit(str(out), device=V550_DEVICE)
        self.assertEqual(result["captured_at"], SCANNED_AT)
        record = metadata.meta_path(out)
        self.assertEqual(result["metadata_record"], str(record))
        loaded = metadata.load(record)
        self.assertEqual((loaded.captured_at, loaded.filled()), (SCANNED_AT, {}))

    def test_the_scan_itself_is_exactly_what_the_scanner_wrote(self):
        out = self.tmp / "roll_001.tiff"
        written = {}
        real = self.backend.run

        def spy(cmd, **kwargs):
            proc = real(cmd, **kwargs)
            if "-o" in cmd:
                written["bytes"] = Path(cmd[cmd.index("-o") + 1]).read_bytes()
            return proc

        with mock.patch("studio.acquire.subprocess.run", new=spy):
            acquire.scan_8bit(str(out), device=V550_DEVICE)
        self.assertEqual(out.read_bytes(), written["bytes"])

    def test_the_time_is_taken_when_the_scan_starts_not_afterwards(self):
        out = self.tmp / "a.tiff"
        stamps = iter(["2026-12-20T10:00:00+00:00", "2026-12-20T10:09:00+00:00"])
        with mock.patch.object(metadata, "now_utc", lambda: next(stamps)):
            result = acquire.scan_8bit(str(out), device=V550_DEVICE)
        self.assertEqual(result["captured_at"], "2026-12-20T10:00:00+00:00")

    def test_a_record_that_cannot_be_written_never_fails_the_scan(self):
        out = self.tmp / "b.tiff"
        with mock.patch.object(metadata, "save", side_effect=OSError("read-only folder")):
            result = acquire.scan_8bit(str(out), device=V550_DEVICE)
        self.assertEqual(result["exit_code"], 0)
        self.assertTrue(out.is_file())
        self.assertIsNone(result["metadata_record"])
        self.assertTrue(result["captured_at"])

    def test_a_failed_scan_records_nothing(self):
        out = self.tmp / "c.tiff"
        backend = FakeScannerBackend(fail_outputs=[str(out)])
        with mock.patch("studio.acquire.subprocess.run", new=backend.run):
            with self.assertRaises(acquire.AcquisitionError):
                acquire.scan_8bit(str(out), device=V550_DEVICE)
        self.assertEqual(list(self.tmp.glob("c.tiff*")), [])

    def test_scan_frame_records_it_too(self):
        out = self.tmp / "frame.tiff"
        result = acquire.scan_frame(str(out), (10, 10, 40, 30), device=V550_DEVICE)
        self.assertEqual(metadata.load(metadata.meta_path(out)).captured_at, result["captured_at"])

    def test_the_command_is_unchanged(self):
        acquire.scan_8bit(str(self.tmp / "d.tiff"), device=V550_DEVICE)
        scan = [c for c in self.backend.calls if "-L" not in c][0]
        self.assertEqual(
            " ".join(scan),
            f"scanimage -d {V550_DEVICE} --source Flatbed --mode Color --depth 8 "
            f"--resolution 400 --format tiff -o {self.tmp / 'd.tiff'} "
            "-l 0 -t 0 -x 215.9 -y 297.18",
        )

    def test_each_new_scan_time_replaces_the_one_before(self):
        image = self.tmp / "e.tiff"
        image.write_bytes(b"x")
        first = metadata.record_capture_time(image, "2026-12-20T10:00:00+00:00")
        self.assertEqual(metadata.record_capture_time(image, "2027-01-01T00:00:00+00:00"), first)
        self.assertEqual(metadata.load(first).captured_at, "2027-01-01T00:00:00+00:00")
        self.assertEqual(image.read_bytes(), b"x")

    def test_a_new_scan_starts_a_fresh_record(self):
        # River, 2026-12-21: a scan saved over a file is a new picture, so
        # nothing from the earlier record carries over.
        image = self.tmp / "f.tiff"
        image.write_bytes(b"x")
        record = metadata.meta_path(image)
        metadata.save(metadata.Record({"title": "Mine"}, "2026-01-01T00:00:00+00:00"), record)
        metadata.record_capture_time(image, SCANNED_AT)
        loaded = metadata.load(record)
        self.assertEqual((loaded.filled(), loaded.captured_at), ({}, SCANNED_AT))

    def test_an_unreadable_record_is_replaced_by_the_new_scan(self):
        image = self.tmp / "g.tiff"
        image.write_bytes(b"x")
        record = metadata.meta_path(image)
        record.write_text("{bad", encoding="utf-8")
        self.assertEqual(metadata.record_capture_time(image, SCANNED_AT), record)
        self.assertEqual(metadata.load(record).captured_at, SCANNED_AT)

    def test_scanning_twice_to_one_file_exports_the_second_scan_time(self):
        # Luz's #293 review: the second scan's time must win, in the record
        # and in the archive, and none of the first record's fields stay.
        out = self.tmp / "same.tiff"
        with mock.patch.object(metadata, "now_utc", return_value="2026-12-20T09:00:00+00:00"):
            acquire.scan_8bit(str(out), device=V550_DEVICE)
        first = metadata.load(metadata.meta_path(out))
        first.fields["title"] = "The first picture"
        metadata.save(first, metadata.meta_path(out))
        with mock.patch.object(metadata, "now_utc", return_value="2026-12-21T15:30:00+00:00"):
            result = acquire.scan_8bit(str(out), device=V550_DEVICE)
        self.assertEqual(result["captured_at"], "2026-12-21T15:30:00+00:00")
        loaded = metadata.load(metadata.meta_path(out))
        self.assertEqual((loaded.captured_at, loaded.filled()), ("2026-12-21T15:30:00+00:00", {}))
        exported = export_scan(original_path=str(out), output_dir=str(self.tmp / "archive"))
        manifest = json.loads(Path(exported["manifest_path"]).read_text())
        self.assertEqual(manifest["metadata"]["captured_at"], "2026-12-21T15:30:00+00:00")
        self.assertEqual(manifest["metadata"]["fields"], {})

    def test_record_capture_time_never_raises(self):
        self.assertIsNone(metadata.record_capture_time(None))
        self.assertIsNone(metadata.record_capture_time(self.tmp / "h.tiff", "not a time"))
        self.assertIsNone(metadata.record_capture_time(self.tmp / "no-such-dir" / "i.tiff"))

    def test_an_export_reports_the_scan_time_not_the_export_time(self):
        out = self.tmp / "roll.tiff"
        with mock.patch.object(metadata, "now_utc", return_value="2026-01-05T08:00:00+00:00"):
            acquire.scan_8bit(str(out), device=V550_DEVICE)
        result = export_scan(original_path=str(out), output_dir=str(self.tmp / "archive"))
        manifest = json.loads(Path(result["manifest_path"]).read_text())
        self.assertEqual(manifest["metadata"]["captured_at"], "2026-01-05T08:00:00+00:00")
        self.assertNotEqual(manifest["timestamp"][:10], "2026-01-05")
        self.assertEqual(manifest["metadata"]["fields"], {})

    def test_a_file_with_no_scan_time_says_so_plainly(self):
        image = self.tmp / "old.tiff"
        noise_image().save(image, format="TIFF")
        metadata.save(metadata.Record({"title": "Old"}), metadata.meta_path(image))
        result = export_scan(original_path=str(image), output_dir=str(self.tmp / "archive"))
        manifest = json.loads(Path(result["manifest_path"]).read_text())
        self.assertIsNone(manifest["metadata"]["captured_at"])
        self.assertEqual(manifest["metadata"]["captured_at_note"], "not recorded for this file")


class MergedExposureScanTimeTests(unittest.TestCase):
    """Luz's #293 review: multi-pass and multi-sample exposures get the scan
    time on their own merged file, and the pass files keep no records."""

    def setUp(self):
        from studio import hdr

        self.tmp = make_scratch_dir()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.backend = FakeScannerBackend()
        for target, new in (
            ("studio.acquire.subprocess.run", self.backend.run),
            ("studio.acquire.time.sleep", lambda _s: None),
        ):
            patcher = mock.patch(target, new=new)
            patcher.start()
            self.addCleanup(patcher.stop)

        def fake_merge(inputs, output, **_kw):
            shutil.copyfile(inputs[0], output)
            return {"success": True, "error": None, "report": {}}

        for name in ("merge_passes", "average_passes"):
            patcher = mock.patch.object(hdr, name, fake_merge)
            patcher.start()
            self.addCleanup(patcher.stop)

    def run_exposure(self, **settings):
        from studio import jobs

        exposure = {"mm": (10.0, 10.0, 30.0, 20.0), "brightness": 0, "contrast": 0, **settings}
        stamps = iter(["2026-12-21T08:00:00+00:00"] + ["2026-12-21T08:05:00+00:00"] * 20)
        with mock.patch.object(metadata, "now_utc", lambda: next(stamps)):
            result = jobs.run_exposure(exposure, str(self.tmp), "roll_exposure01", {"resolution": 100})
        self.assertTrue(result["ok"], result)
        return Path(result["capture"])

    def check(self, capture, pass_names):
        self.assertEqual(capture.name, "roll_exposure01.tiff")
        loaded = metadata.load(metadata.meta_path(capture))
        self.assertEqual(loaded.captured_at, "2026-12-21T08:00:00+00:00")
        for name in pass_names:
            self.assertTrue((self.tmp / name).is_file(), name)  # the pass file is kept
            self.assertFalse(metadata.meta_path(self.tmp / name).exists(), name)
        records = sorted(p.name for p in self.tmp.glob("*.lumenosity.meta.json"))
        self.assertEqual(records, ["roll_exposure01.tiff.lumenosity.meta.json"])
        exported = export_scan(original_path=str(capture), output_dir=str(self.tmp / "archive"))
        manifest = json.loads(Path(exported["manifest_path"]).read_text())
        self.assertEqual(manifest["metadata"]["captured_at"], "2026-12-21T08:00:00+00:00")

    def test_a_multi_pass_exposure_records_the_time_on_the_merged_file(self):
        capture = self.run_exposure(multipass=20)
        self.check(capture, ["roll_exposure01_p1.tiff", "roll_exposure01_p2.tiff"])

    def test_a_multi_sample_exposure_records_the_time_on_the_averaged_file(self):
        capture = self.run_exposure(multisample=4)
        self.check(capture, [f"roll_exposure01_p{n}.tiff" for n in range(1, 5)])

    def test_a_single_pass_exposure_still_records_it(self):
        capture = self.run_exposure()
        self.check(capture, [])

    def test_discard_record_never_raises_and_never_touches_the_image(self):
        image = self.tmp / "p.tiff"
        image.write_bytes(b"x")
        metadata.record_capture_time(image, SCANNED_AT)
        self.assertTrue(metadata.discard_record(image))
        self.assertFalse(metadata.discard_record(image))
        self.assertFalse(metadata.discard_record(None))
        self.assertEqual(image.read_bytes(), b"x")


class ExifDirectoryTests(_Case):
    """Luz's #293 review: the scan time's zone, and stale directory pointers."""

    def test_the_scan_time_says_it_is_utc(self):
        positive = self.make_positive()
        metadata.embed_metadata(positive, metadata.Record({}, "2026-12-20T17:45:10+01:00"))
        with Image.open(positive) as im:
            sub = im.getexif().get_ifd(0x8769)
        self.assertEqual((sub[36868], sub[36882]), ("2026:12:20 16:45:10", "+00:00"))
        result = metadata.embed_metadata(positive, metadata.Record({}, SCANNED_AT))
        self.assertIn("OffsetTimeDigitized", result["tags"])

    def test_no_offset_without_a_scan_time(self):
        positive = self.make_positive()
        metadata.embed_metadata(positive, metadata.Record({"date_taken": "2026-01-02"}))
        with Image.open(positive) as im:
            self.assertNotIn(36882, im.getexif().get_ifd(0x8769))

    def test_gps_and_interop_pointers_are_dropped_not_copied(self):
        positive = self.src / "gps.jpg"
        exif = Image.Exif()
        exif[271] = "SomeMaker"
        exif[0x8825] = {1: "N", 2: (51.0, 30.0, 0.0)}
        exif[0x8769] = {0xA005: {1: "R98"}, 0x9003: "2020:01:01 00:00:00"}
        noise_image().save(positive, format="JPEG", quality=90, exif=exif)
        with Image.open(positive) as im:
            self.assertIn(0x8825, im.getexif())  # the fixture really has one
        result = metadata.embed_metadata(positive, metadata.Record({"photographer": "A"}, SCANNED_AT))
        self.assertTrue(result["success"], result)
        with Image.open(positive) as im:
            kept = im.getexif()
            sub = kept.get_ifd(0x8769)
        self.assertEqual((kept[271], kept[315]), ("SomeMaker", "A"))
        self.assertNotIn(0x8825, kept)
        self.assertNotIn(0xA005, sub)
        self.assertEqual(sub[0x9003], "2020:01:01 00:00:00")  # other Exif tags stay


class XmpReaderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = make_scratch_dir()
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_entities_and_huge_files_and_junk_are_refused(self):
        path = self.tmp / "x.xmp"
        for name, data in (
            ("a DOCTYPE", b'<?xml version="1.0"?><!DOCTYPE a [<!ENTITY b "c">]><a/>'),
            ("huge", b"<a>" + b"x" * (XMP_LIMIT_BYTES + 1) + b"</a>"),
            ("not xml", b"hello"),
            ("no description", b"<a/>"),
        ):
            with self.subTest(name):
                path.write_bytes(data)
                with self.assertRaises(ValueError):
                    metadata.read_xmp(path)

    def test_markup_in_a_value_is_escaped_and_survives(self):
        record = metadata.Record({"title": "<b>5 & 6</b>", "notes": "line 1\nline 2"})
        path = metadata.write_xmp(record, self.tmp / "x.xmp")
        self.assertNotIn("<b>", path.read_text(encoding="utf-8"))
        self.assertEqual(metadata.read_xmp(path).filled(), record.filled())


if __name__ == "__main__":
    unittest.main()
