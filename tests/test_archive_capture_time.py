"""Issue #314 — the archive index shows the scan time of real scans.

#114's archive index (``studio/archive_db.py``) took a frame's capture
time only from the TIFF DateTime tag (306). scanimage does not write it,
so every real scan had none, although #116 records the scan time in a
metadata record beside it. The index now takes the time from, in order:
the scan time in the frame's metadata record (``<scan>.lumenosity.meta.json``),
EXIF DateTimeDigitized, TIFF tag 306. Every time is stored in one form,
ISO 8601 in UTC (whole seconds), and refreshed on each ingest.

The acceptance list of #314, one class each:

- ``RecordTimeTests``: a scan with a #116 record and no tag 306 shows the
  record's time (it showed none before), and the record comes first.
- ``FileTimeTests``: a file with only EXIF DateTimeDigitized shows that
  time; a file with only tag 306 shows that; EXIF comes before tag 306.
- ``ReingestTests``: re-ingesting after the record appears updates the
  time, and an ingest with nothing new writes nothing.

Plus ``TimeZoneTests`` (EXIF offset tags; a time with no offset is read as
UTC whatever the computer's zone) and ``AssumptionTests`` (a frame with
none of the three has no capture time; neither a scan nor its record is
ever modified). Headless: no GTK, no scanner.

Issue: https://github.com/NRC2021/densilume/issues/314

Run from the repo root:

    python3 -m unittest tests.test_archive_capture_time -v
"""

import os
import sqlite3
import sys
import time
import unittest
from contextlib import closing
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from PIL import Image  # noqa: E402

from studio import metadata  # noqa: E402
from tests.test_archive_db import _ArchiveCase, dump, make_image, snapshot  # noqa: E402

#: EXIF tags (EXIF 2.31): the Exif directory, its DateTimeDigitized and
#: the offset tags for it and for the main directory's DateTime (306).
EXIF_IFD = 0x8769
DATETIME = 306
DATETIME_DIGITIZED = 0x9004
OFFSET_TIME = 0x9010
OFFSET_TIME_DIGITIZED = 0x9012

#: A scan time as #116's scanner code records it (UTC, whole seconds).
SCANNED = "2026-12-20T14:05:09+00:00"


def make_dated(path, digitized=None, digitized_offset=None, tag_306=None, offset_306=None,
               **save):
    """An image whose EXIF holds only the date tags given."""
    image = Image.new("RGB", (16, 12), (90, 80, 70))
    exif = image.getexif()
    sub = {
        tag: value
        for tag, value in (
            (DATETIME_DIGITIZED, digitized),
            (OFFSET_TIME_DIGITIZED, digitized_offset),
            (OFFSET_TIME, offset_306),
        )
        if value is not None
    }
    if sub:
        ifd = exif.get_ifd(EXIF_IFD)
        ifd.update(sub)
        exif[EXIF_IFD] = ifd
    if tag_306 is not None:
        exif[DATETIME] = tag_306
    image.save(path, exif=exif, **save)
    return path


def tag_306_of(path):
    with Image.open(path) as image:
        return image.getexif().get(DATETIME)


class _CaptureTimeCase(_ArchiveCase):
    def times(self, folder=None):
        """``{file name: capture_time}`` after ingesting ``folder`` (the roll)."""
        db = self.db if hasattr(self, "db") else self.open()
        self.db = db
        db.ingest_folder(folder or self.roll)
        return {Path(frame["path"]).name: frame["capture_time"] for frame in db.frames()}

    def time_of(self, path):
        return self.times(Path(path).parent)[Path(path).name]


class RecordTimeTests(_CaptureTimeCase):
    """A scan with a #116 record and no tag 306 shows the record's time."""

    def test_a_scan_with_a_record_and_no_tag_306_shows_the_record_time(self):
        scan = make_image(self.roll / "scan_001.tiff")  # as scanimage writes it: no dates
        self.assertIsNone(tag_306_of(scan))
        self.assertEqual(metadata.record_capture_time(scan, SCANNED), metadata.meta_path(scan))

        self.assertEqual(self.time_of(scan), SCANNED)

    def test_the_record_comes_before_exif_and_tag_306(self):
        scan = make_dated(
            self.roll / "scan_001.tiff",
            digitized="2026:12:02 08:15:00", tag_306="2026:12:01 09:30:00",
        )
        metadata.record_capture_time(scan, SCANNED)
        self.assertEqual(self.time_of(scan), SCANNED)

    def test_an_adjusted_file_takes_the_record_of_the_capture_it_came_from(self):
        capture = make_image(self.roll / "roll_exposure01.tiff")
        adjusted = make_image(self.roll / "roll_exposure01_adjusted.tiff", (1, 2, 3))
        metadata.record_capture_time(capture, SCANNED)
        self.assertEqual(
            self.times(),
            {"roll_exposure01.tiff": SCANNED, "roll_exposure01_adjusted.tiff": SCANNED},
        )
        self.assertFalse(metadata.meta_path(adjusted).exists())

    def test_an_unreadable_record_or_one_with_no_scan_time_gives_way_to_the_file(self):
        broken = make_dated(self.roll / "broken.tiff", tag_306="2026:12:01 09:30:00")
        metadata.meta_path(broken).write_text("{not json", encoding="utf-8")
        untimed = make_dated(self.roll / "untimed.jpg", digitized="2026:12:02 08:15:00")
        metadata.save(metadata.Record(fields={"title": "Pier"}), metadata.meta_path(untimed))
        self.assertEqual(
            self.times(),
            {"broken.tiff": "2026-12-01T09:30:00+00:00", "untimed.jpg": "2026-12-02T08:15:00+00:00"},
        )


class FileTimeTests(_CaptureTimeCase):
    """Without a record: EXIF DateTimeDigitized, then TIFF tag 306."""

    def test_a_file_with_only_exif_datetimedigitized_shows_that_time(self):
        for name in ("only-exif.jpg", "only-exif.tiff", "only-exif.png"):
            make_dated(self.roll / name, digitized="2026:12:02 08:15:00")
        self.assertEqual(
            self.times(),
            {
                "only-exif.jpg": "2026-12-02T08:15:00+00:00",
                "only-exif.png": "2026-12-02T08:15:00+00:00",
                "only-exif.tiff": "2026-12-02T08:15:00+00:00",
            },
        )

    def test_a_file_with_only_tag_306_shows_that_time(self):
        scan = make_dated(self.roll / "only-306.tiff", tag_306="2026:12:01 09:30:00")
        self.assertEqual(self.time_of(scan), "2026-12-01T09:30:00+00:00")

    def test_exif_datetimedigitized_comes_before_tag_306(self):
        scan = make_dated(
            self.roll / "both.tiff", digitized="2026:12:02 08:15:00", tag_306="2026:12:01 09:30:00"
        )
        self.assertEqual(self.time_of(scan), "2026-12-02T08:15:00+00:00")

    def test_a_tag_that_holds_no_date_and_time_is_passed_over(self):
        # EXIF writes blanks for an unknown time; some programs write zeros.
        make_dated(
            self.roll / "blank-digitized.tiff",
            digitized="    :  :     :  :  ", tag_306="2026:12:01 09:30:00",
        )
        make_dated(self.roll / "zeros.tiff", digitized="0000:00:00 00:00:00")
        make_dated(self.roll / "words.tiff", tag_306="not a date")
        make_dated(self.roll / "no-day.tiff", tag_306="2026:02:30 10:00:00")
        make_dated(self.roll / "no-time.tiff", tag_306="2026-12-01")  # no time of day
        self.assertEqual(
            self.times(),
            {
                "blank-digitized.tiff": "2026-12-01T09:30:00+00:00",
                "no-day.tiff": None,
                "no-time.tiff": None,
                "words.tiff": None,
                "zeros.tiff": None,
            },
        )


class TimeZoneTests(_CaptureTimeCase):
    """Every time is stored in UTC; EXIF's offset tags give an EXIF time's zone."""

    def test_an_exif_offset_tag_gives_the_zone(self):
        make_dated(self.roll / "plus2.jpg", digitized="2026:12:02 08:15:00", digitized_offset="+02:00")
        make_dated(self.roll / "minus5.tiff", tag_306="2026:12:01 09:30:00", offset_306="-05:00")
        make_dated(self.roll / "half.tiff", tag_306="2026:12:01 09:30:00", offset_306="+05:30")
        # An offset tag that holds no offset (EXIF's blanks, out of range) counts as none.
        make_dated(self.roll / "blank.jpg", digitized="2026:12:02 08:15:00", digitized_offset="   :  ")
        make_dated(self.roll / "wild.tiff", tag_306="2026:12:01 09:30:00", offset_306="+24:00")
        make_dated(self.roll / "minutes.tiff", tag_306="2026:12:01 09:30:00", offset_306="+05:99")
        self.assertEqual(
            self.times(),
            {
                "blank.jpg": "2026-12-02T08:15:00+00:00",
                "half.tiff": "2026-12-01T04:00:00+00:00",
                "minus5.tiff": "2026-12-01T14:30:00+00:00",
                "minutes.tiff": "2026-12-01T09:30:00+00:00",
                "plus2.jpg": "2026-12-02T06:15:00+00:00",
                "wild.tiff": "2026-12-01T09:30:00+00:00",
            },
        )

    @unittest.skipUnless(hasattr(time, "tzset"), "needs time.tzset")
    def test_a_time_with_no_offset_is_read_as_utc_whatever_the_computer_zone(self):
        old = os.environ.get("TZ")

        def restore():
            if old is None:
                os.environ.pop("TZ", None)
            else:
                os.environ["TZ"] = old
            time.tzset()

        self.addCleanup(restore)
        os.environ["TZ"] = "America/New_York"
        time.tzset()
        scan = make_dated(self.roll / "local.tiff", tag_306="2026:07:01 09:30:00")
        self.assertEqual(self.time_of(scan), "2026-07-01T09:30:00+00:00")

    def test_a_record_time_in_another_zone_or_with_a_fraction_is_stored_in_utc_seconds(self):
        plus1 = make_image(self.roll / "plus1.tiff")
        fraction = make_image(self.roll / "fraction.tiff", (1, 2, 3))
        metadata.record_capture_time(plus1, "2026-12-20T15:05:09+01:00")
        metadata.record_capture_time(fraction, "2026-12-20T14:05:09.750000+00:00")
        self.assertEqual(self.times(), {"fraction.tiff": SCANNED, "plus1.tiff": SCANNED})


class ReingestTests(_CaptureTimeCase):
    """Re-ingesting after the record appears updates the time."""

    def test_reingesting_after_the_record_appears_updates_the_time(self):
        scan = make_image(self.roll / "scan_001.tiff")
        self.assertIsNone(self.time_of(scan))

        metadata.record_capture_time(scan, SCANNED)
        report = self.db.ingest_folder(self.roll)

        self.assertEqual((report["added"], report["unchanged"]), ([], 1))
        self.assertEqual(self.db.frames()[0]["capture_time"], SCANNED)

    def test_a_record_that_appears_later_replaces_a_tag_306_time(self):
        scan = make_dated(self.roll / "scan_001.tiff", tag_306="2026:12:01 09:30:00")
        self.assertEqual(self.time_of(scan), "2026-12-01T09:30:00+00:00")
        metadata.record_capture_time(scan, SCANNED)
        self.assertEqual(self.time_of(scan), SCANNED)
        metadata.record_capture_time(scan, "2026-12-21T10:00:00+00:00")  # the record rewritten
        self.assertEqual(self.time_of(scan), "2026-12-21T10:00:00+00:00")

    def test_a_touched_file_with_the_same_bytes_is_refreshed_too(self):
        scan = make_image(self.roll / "scan_001.tiff")
        self.assertIsNone(self.time_of(scan))
        stat = scan.stat()
        os.utime(scan, ns=(stat.st_atime_ns, stat.st_mtime_ns + 5_000_000_000))
        metadata.record_capture_time(scan, SCANNED)
        self.assertEqual(self.time_of(scan), SCANNED)
        self.assertEqual(self.db.frames()[0]["status"], "ok")

    def test_an_ingest_with_nothing_new_writes_nothing(self):
        scan = make_image(self.roll / "scan_001.tiff")
        make_dated(self.roll / "dated.tiff", tag_306="2026:12:01 09:30:00")
        make_image(self.roll / "plain.png")
        metadata.record_capture_time(scan, SCANNED)
        self.assertEqual(
            self.times(),
            {"dated.tiff": "2026-12-01T09:30:00+00:00", "plain.png": None, "scan_001.tiff": SCANNED},
        )
        before = dump(self.db_path)
        self.db.ingest_folder(self.roll)
        self.assertEqual(dump(self.db_path), before)

    def test_a_time_stored_in_the_old_form_is_rewritten_in_the_one_form(self):
        scan = make_dated(self.roll / "scan_001.tiff", tag_306="2026:12:01 09:30:00")
        self.assertEqual(self.time_of(scan), "2026-12-01T09:30:00+00:00")
        # What the index stored before #314: tag 306's text as it stands.
        with closing(sqlite3.connect(str(self.db_path))) as conn, conn:
            conn.execute("UPDATE frames SET capture_time = '2026:12:01 09:30:00'")
        self.assertEqual(self.time_of(scan), "2026-12-01T09:30:00+00:00")

    def test_when_nothing_gives_a_time_any_more_the_recorded_time_stays(self):
        scan = make_image(self.roll / "scan_001.tiff")
        metadata.record_capture_time(scan, SCANNED)
        self.assertEqual(self.time_of(scan), SCANNED)
        metadata.discard_record(scan)  # the same bytes: still the same scan
        self.assertEqual(self.time_of(scan), SCANNED)
        # A time given through record_capture stays too, as before #314.
        frame_id = self.db.frames()[0]["id"]
        self.db.record_capture(frame_id, capture_time="2026-12-19T08:00:00+00:00")
        self.assertEqual(self.time_of(scan), "2026-12-19T08:00:00+00:00")

    def test_a_changed_file_keeps_its_time_until_its_new_checksum_is_accepted(self):
        scan = make_image(self.roll / "scan_001.tiff")
        metadata.record_capture_time(scan, SCANNED)
        self.assertEqual(self.time_of(scan), SCANNED)
        # A new scan written over the same name: new bytes and a fresh record.
        make_image(scan, (200, 10, 10))
        stat = scan.stat()
        os.utime(scan, ns=(stat.st_atime_ns, stat.st_mtime_ns + 5_000_000_000))
        metadata.record_capture_time(scan, "2026-12-22T11:00:00+00:00")
        self.assertEqual(self.time_of(scan), SCANNED)
        frame_id = self.db.frames()[0]["id"]
        self.assertEqual(self.db.frame(frame_id, verify=False)["status"], "changed")

        self.db.accept_current_checksum(frame_id)
        self.assertEqual(self.time_of(scan), "2026-12-22T11:00:00+00:00")


class AssumptionTests(_CaptureTimeCase):
    """#314's assumptions: no time is made up, and files are only read."""

    def test_a_frame_with_none_of_the_three_has_no_capture_time(self):
        recorded = make_image(self.roll / "scan_001.tiff")
        make_image(self.roll / "scan_002.tiff", (1, 2, 3))
        make_image(self.roll / "scan_003.jpg", format="JPEG")
        make_image(self.roll / "scan_004.png")
        metadata.record_capture_time(recorded, SCANNED)
        self.assertEqual(
            self.times(),
            {"scan_001.tiff": SCANNED, "scan_002.tiff": None, "scan_003.jpg": None,
             "scan_004.png": None},
        )

    def test_neither_a_scan_nor_its_record_is_modified(self):
        scan = make_image(self.roll / "scan_001.tiff")
        make_dated(self.roll / "dated.jpg", digitized="2026:12:02 08:15:00", digitized_offset="+02:00")
        make_dated(self.roll / "old.tiff", tag_306="2026:12:01 09:30:00")
        self.times()
        metadata.record_capture_time(scan, SCANNED)
        before = snapshot(self.roll)

        self.assertEqual(self.time_of(scan), SCANNED)
        self.db.ingest_folder(self.roll)

        self.assertEqual(snapshot(self.roll), before)
        self.assertEqual(sorted(p.name for p in self.roll.iterdir()), sorted(before))


if __name__ == "__main__":
    unittest.main()
