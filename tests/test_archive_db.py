"""Issue #114 — the project, roll and frame store (``studio/archive_db.py``).

The acceptance list of #114, one class each:

- ``MigrationTests``: a version-1 archive (built here from a FROZEN copy of
  the version-1 schema, so a later edit to the module cannot hide a
  broken migration) opens at the current version with every row and
  value intact (version 3's own check is in ``test_archive_fold``); a
  failed migration leaves the file as it was; an archive from a newer
  Densilume, or a file that is not an archive, is refused and untouched.
- ``IngestTwiceTests``: ingesting the same folder twice changes nothing.
- ``ChecksumTests``: a checksum mismatch is detected and reported, on read
  and on ingest, and the recorded checksum is never silently replaced.
- ``LockingTests`` (Luz's review on PR #292): reads and ratings on another
  connection are not blocked while a roll is hashed, reading an unchanged
  frame writes nothing, a whole-roll check commits once, connections
  creating an archive at once take turns, and SQLite's failures are
  ``ValueError``s that keep the real error.

Plus: files are never modified (bytes and modification times compared),
ratings/labels/tags, capture details, and the ValueError contract.
Headless: no GTK, no scanner.

Issue: https://github.com/NRC2021/densilume/issues/114

Run from the repo root:

    python3 -m unittest tests.test_archive_db -v
"""

import json
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from PIL import Image  # noqa: E402

from studio import archive_db  # noqa: E402
from studio import recipe as recipe_module  # noqa: E402

_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None

#: The version-1 schema exactly as released (frozen: never edit).
V1_SCHEMA = (
    "PRAGMA application_id = 1146309709",
    """CREATE TABLE projects (
        id INTEGER PRIMARY KEY,
        name TEXT NOT NULL UNIQUE,
        created_at TEXT NOT NULL
    )""",
    """CREATE TABLE rolls (
        id INTEGER PRIMARY KEY,
        project_id INTEGER REFERENCES projects(id) ON DELETE RESTRICT,
        name TEXT NOT NULL,
        folder TEXT NOT NULL UNIQUE,
        created_at TEXT NOT NULL
    )""",
    """CREATE TABLE frames (
        id INTEGER PRIMARY KEY,
        roll_id INTEGER NOT NULL REFERENCES rolls(id) ON DELETE RESTRICT,
        path TEXT NOT NULL UNIQUE,
        size INTEGER NOT NULL,
        mtime_ns INTEGER NOT NULL,
        sha256 TEXT NOT NULL,
        capture_time TEXT,
        device TEXT,
        scan_settings TEXT,
        recipe_hash TEXT,
        added_at TEXT NOT NULL
    )""",
    "CREATE INDEX frames_roll ON frames(roll_id)",
    "PRAGMA user_version = 1",
)

V1_PROJECTS = [(1, "Band 2026", "2026-11-01T10:00:00+00:00"), (2, "Family", "2026-11-02T10:00:00+00:00")]
V1_ROLLS = [
    (1, 1, "Roll 1", "/scans/band/roll1", "2026-11-01T10:05:00+00:00"),
    (2, None, "Loose", "/scans/loose", "2026-11-03T09:00:00+00:00"),
]
V1_FRAMES = [
    (1, 1, "/scans/band/roll1/f01.tiff", 1000, 111, "a" * 64, "2026:11:01 10:00:00",
     "EPSON Perfection V550", '{"dpi": [2400.0, 2400.0]}', "b" * 64, "2026-11-01T10:06:00+00:00"),
    (2, 1, "/scans/band/roll1/f02.tiff", 2000, 222, "c" * 64, None, None, None, None,
     "2026-11-01T10:06:01+00:00"),
    (3, 2, "/scans/loose/x.png", 3000, 333, "d" * 64, None, "Ünïcode device", None, None,
     "2026-11-03T09:01:00+00:00"),
]


def make_scratch_dir():
    return Path(tempfile.mkdtemp(prefix="pn-archive-db-", dir=_SCRATCH_BASE)).resolve()


def make_v1_archive(path):
    """A version-1 archive at ``path`` holding the V1_* rows."""
    conn = sqlite3.connect(str(path), isolation_level=None)
    conn.execute("BEGIN")
    for statement in V1_SCHEMA:
        conn.execute(statement)
    conn.executemany("INSERT INTO projects VALUES (?, ?, ?)", V1_PROJECTS)
    conn.executemany("INSERT INTO rolls VALUES (?, ?, ?, ?, ?)", V1_ROLLS)
    conn.executemany("INSERT INTO frames VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", V1_FRAMES)
    conn.execute("COMMIT")
    conn.close()


def dump(path):
    """Every row of every table, plus the schema version, read raw."""
    conn = sqlite3.connect(str(path))
    try:
        tables = [
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' "
                "AND name NOT LIKE 'sqlite_%' ORDER BY name"
            )
        ]
        data = {
            table: conn.execute(f"SELECT * FROM {table} ORDER BY rowid").fetchall()
            for table in tables
        }
        data["user_version"] = conn.execute("PRAGMA user_version").fetchone()[0]
        return data
    finally:
        conn.close()


def make_image(path, color=(120, 110, 100), size=(16, 12), **save):
    Image.new("RGB", size, color).save(path, **save)
    return path


def snapshot(folder):
    """``{name: (bytes, mtime_ns)}`` for every file under ``folder``."""
    return {
        str(p.relative_to(folder)): (p.read_bytes(), p.stat().st_mtime_ns)
        for p in sorted(folder.rglob("*"))
        if p.is_file()
    }


class _ArchiveCase(unittest.TestCase):
    def setUp(self):
        self.tmp = make_scratch_dir()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.db_path = self.tmp / "archive.db"
        self.roll = self.tmp / "roll1"
        self.roll.mkdir()

    def open(self, **kwargs):
        db = archive_db.open_archive(self.db_path, **kwargs)
        self.addCleanup(db.close)
        return db


class MigrationTests(_ArchiveCase):
    """Migration from a version-1 sample to the current version; no row is
    ever lost."""

    def test_a_v1_archive_opens_at_the_current_version_with_every_row_and_value(self):
        make_v1_archive(self.db_path)
        before = dump(self.db_path)
        self.assertEqual(before["user_version"], 1)

        db = self.open()

        self.assertEqual(db.schema_version, archive_db.SCHEMA_VERSION)
        after = dump(self.db_path)
        self.assertEqual(after["projects"], before["projects"])
        self.assertEqual(after["rolls"], before["rolls"])
        # Each v1 frame is intact, with the two new columns appended:
        # status "ok" and never verified.
        self.assertEqual(
            after["frames"], [tuple(row) + ("ok", None) for row in before["frames"]]
        )
        self.assertEqual(after["ratings"], [])
        self.assertEqual(after["tags"], [])
        self.assertEqual(after["frame_tags"], [])

    def test_the_new_tables_work_on_migrated_frames(self):
        make_v1_archive(self.db_path)
        db = self.open()
        db.set_rating(1, 5)
        db.set_label(1, "green")
        db.add_tag(3, "family")
        self.assertEqual(db.rating(1), {"stars": 5, "label": "green"})
        self.assertEqual(db.tags(3), ["family"])
        self.assertEqual([f["id"] for f in db.frames_with_sha256("a" * 64)], [1])
        self.assertEqual([r["name"] for r in db.rolls(project_id=1)], ["Roll 1"])

    def test_a_new_archive_runs_every_migration(self):
        db = self.open()
        self.assertEqual(db.schema_version, archive_db.SCHEMA_VERSION)
        conn = sqlite3.connect(str(self.db_path))
        self.addCleanup(conn.close)
        self.assertEqual(
            conn.execute("PRAGMA application_id").fetchone()[0], archive_db.APPLICATION_ID
        )

    def test_reopening_an_up_to_date_archive_changes_nothing(self):
        db = self.open()
        db.close()
        before = dump(self.db_path)
        self.open()
        self.assertEqual(dump(self.db_path), before)

    def test_a_failed_migration_rolls_back_and_keeps_every_row(self):
        make_v1_archive(self.db_path)
        before = dump(self.db_path)
        broken = dict(archive_db.MIGRATIONS)
        broken[2] = archive_db.MIGRATIONS[2][:3] + ("THIS IS NOT SQL",)

        with self.assertRaises(archive_db.ArchiveDatabaseError) as caught:
            archive_db.open_archive(self.db_path, migrations=broken)
        self.assertIsInstance(caught.exception, ValueError)
        self.assertIsInstance(caught.exception.__cause__, sqlite3.Error)

        self.assertEqual(dump(self.db_path), before)  # still v1, nothing added
        db = self.open()  # and the real migration still works afterwards
        self.assertEqual(db.schema_version, archive_db.SCHEMA_VERSION)
        self.assertEqual(len(db.frames()), 3)

    def test_an_archive_from_a_newer_version_is_refused_and_untouched(self):
        self.open().close()
        conn = sqlite3.connect(str(self.db_path))
        conn.execute(f"PRAGMA user_version = {archive_db.SCHEMA_VERSION + 1}")
        conn.close()
        data = self.db_path.read_bytes()

        with self.assertRaises(archive_db.ArchiveVersionError) as caught:
            archive_db.open_archive(self.db_path)

        self.assertIsInstance(caught.exception, ValueError)
        self.assertIn("newer version of Lumenosity", str(caught.exception))
        self.assertEqual(self.db_path.read_bytes(), data)

    def test_another_programs_database_is_refused_and_untouched(self):
        conn = sqlite3.connect(str(self.db_path))
        conn.execute("CREATE TABLE photos (id INTEGER)")
        conn.execute("INSERT INTO photos VALUES (7)")
        conn.commit()
        conn.close()
        data = self.db_path.read_bytes()
        with self.assertRaises(ValueError):
            archive_db.open_archive(self.db_path)
        self.assertEqual(self.db_path.read_bytes(), data)

    def test_a_file_that_is_not_a_database_is_refused_and_untouched(self):
        self.db_path.write_bytes(b"not a database at all, just some bytes" * 50)
        data = self.db_path.read_bytes()
        with self.assertRaises(ValueError):
            archive_db.open_archive(self.db_path)
        self.assertEqual(self.db_path.read_bytes(), data)

    def test_migrations_only_add(self):
        """Every migration statement creates a table or index, adds a column,
        or sets the archive's id: none can drop, delete or rewrite a row."""
        allowed = ("CREATE TABLE ", "CREATE INDEX ", "PRAGMA APPLICATION_ID ")
        for version, statements in archive_db.MIGRATIONS.items():
            for statement in statements:
                text = " ".join(statement.upper().split())
                with self.subTest(version=version, statement=text[:40]):
                    self.assertTrue(
                        text.startswith(allowed)
                        or (text.startswith("ALTER TABLE ") and " ADD COLUMN " in text),
                        text,
                    )


class IngestTwiceTests(_ArchiveCase):
    """Ingesting the same folder twice changes nothing."""

    def setUp(self):
        super().setUp()
        make_image(self.roll / "f01.tiff", (10, 20, 30))
        make_image(self.roll / "f02.tif", (40, 50, 60))
        make_image(self.roll / "f03.png", (70, 80, 90))
        (self.roll / "notes.txt").write_text("not a scan")
        recipe_module.save_sidecar(
            recipe_module.exposure_to_recipe({"levels": (10, 1.2, 240)}), self.roll / "f01.tiff"
        )

    def test_the_second_ingest_changes_nothing(self):
        db = self.open()
        first = db.ingest_folder(self.roll, project="Band 2026")
        self.assertEqual(len(first["added"]), 3)
        before = dump(self.db_path)

        second = db.ingest_folder(self.roll, project="Band 2026")

        self.assertEqual(dump(self.db_path), before)
        self.assertEqual(second["roll_id"], first["roll_id"])
        self.assertEqual(second["added"], [])
        self.assertEqual(second["unchanged"], 3)
        self.assertEqual(
            (second["changed"], second["missing"], second["unreadable"]), ([], [], [])
        )

    def test_a_second_ingest_through_another_spelling_of_the_path_changes_nothing(self):
        db = self.open()
        db.ingest_folder(self.roll)
        before = dump(self.db_path)
        db.ingest_folder(str(self.roll) + "/./")
        db.ingest_folder(self.tmp / "roll1" / ".." / "roll1")
        self.assertEqual(dump(self.db_path), before)

    def test_ingest_keeps_ratings_tags_and_project(self):
        db = self.open()
        db.ingest_folder(self.roll, project="Band 2026")
        frame = db.frames()[0]["id"]
        db.set_rating(frame, 3)
        db.add_tag(frame, "keeper")
        before = dump(self.db_path)
        db.ingest_folder(self.roll, project="Some other project", roll_name="Renamed")
        self.assertEqual(dump(self.db_path), before)  # an existing roll keeps both

    def test_a_sidecar_saved_since_updates_the_recipe_hash(self):
        db = self.open()
        db.ingest_folder(self.roll)
        target = self.roll / "f02.tif"
        recipe_module.save_sidecar(
            recipe_module.exposure_to_recipe({"sharpen": 2.0}), target
        )
        db.ingest_folder(self.roll)
        frame = next(f for f in db.frames() if f["path"] == str(target))
        self.assertEqual(frame["recipe_hash"], recipe_module.load_sidecar(target)["hash"])

    def test_only_a_new_file_is_added_later(self):
        db = self.open()
        db.ingest_folder(self.roll)
        make_image(self.roll / "f04.jpg", (1, 2, 3), format="JPEG")
        report = db.ingest_folder(self.roll)
        self.assertEqual(report["added"], [str(self.roll / "f04.jpg")])
        self.assertEqual(report["unchanged"], 3)
        self.assertEqual(len(db.frames()), 4)

    def test_what_is_recorded_per_frame(self):
        db = self.open()
        db.ingest_folder(self.roll, project="Band 2026")
        frames = {Path(f["path"]).name: f for f in db.frames()}
        self.assertEqual(sorted(frames), ["f01.tiff", "f02.tif", "f03.png"])
        f01 = frames["f01.tiff"]
        self.assertEqual(f01["sha256"], archive_db.file_sha256(self.roll / "f01.tiff"))
        self.assertEqual(f01["size"], (self.roll / "f01.tiff").stat().st_size)
        self.assertEqual(f01["status"], "ok")
        self.assertEqual(
            f01["recipe_hash"], recipe_module.load_sidecar(self.roll / "f01.tiff")["hash"]
        )
        self.assertIsNone(frames["f02.tif"]["recipe_hash"])
        self.assertEqual(json.loads(f01["scan_settings"])["size"], [16, 12])
        roll = db.rolls()[0]
        self.assertEqual((roll["name"], roll["folder"]), ("roll1", str(self.roll)))
        self.assertEqual(db.projects()[0]["name"], "Band 2026")
        self.assertEqual(roll["project_id"], db.projects()[0]["id"])

    def test_capture_details_come_from_the_file_itself(self):
        tagged = self.tmp / "tagged"
        tagged.mkdir()
        image = Image.new("RGB", (8, 8), (5, 5, 5))
        exif = image.getexif()
        exif[271] = "EPSON"
        exif[272] = "Perfection V550"
        exif[306] = "2026:12:01 09:30:00"
        image.save(tagged / "t.tiff", exif=exif, dpi=(2400, 2400))
        db = self.open()
        db.ingest_folder(tagged)
        frame = db.frames()[0]
        self.assertEqual(frame["device"], "EPSON Perfection V550")
        # Stored in the store's one form, ISO 8601 in UTC (#314).
        self.assertEqual(frame["capture_time"], "2026-12-01T09:30:00+00:00")
        self.assertEqual(json.loads(frame["scan_settings"])["dpi"], [2400.0, 2400.0])
        db.record_capture(frame["id"], device="Epson V550 (epkowa)", scan_settings={"passes": 2})
        frame = db.frame(frame["id"], verify=False)
        self.assertEqual(frame["device"], "Epson V550 (epkowa)")
        self.assertEqual(json.loads(frame["scan_settings"]), {"passes": 2})
        self.assertEqual(frame["capture_time"], "2026-12-01T09:30:00+00:00")

    def test_an_unreadable_image_file_is_reported_not_indexed(self):
        broken = self.roll / "broken.tiff"
        broken.write_bytes(b"x")
        real_sha = archive_db.file_sha256

        def sha_or_refuse(path):
            if Path(path) == broken:
                raise PermissionError(f"permission denied: {path}")
            return real_sha(path)

        db = self.open()
        with mock.patch.object(archive_db, "file_sha256", sha_or_refuse):
            report = db.ingest_folder(self.roll)
        self.assertEqual(report["unreadable"], [str(broken)])
        self.assertNotIn(str(broken), [f["path"] for f in db.frames()])
        self.assertEqual(len(report["added"]), 3)


class ChecksumTests(_ArchiveCase):
    """A checksum mismatch is detected and reported (ARCH-002)."""

    def setUp(self):
        super().setUp()
        self.image = make_image(self.roll / "f01.tiff", (10, 20, 30))
        self.db = self.open()
        self.db.ingest_folder(self.roll)
        self.frame = self.db.frames()[0]
        self.recorded = self.frame["sha256"]

    def change_bytes(self, keep_stat=False):
        """Flip one byte of the image (a fixture this test owns)."""
        stat = self.image.stat()
        data = bytearray(self.image.read_bytes())
        data[-1] ^= 0xFF
        self.image.write_bytes(bytes(data))
        if keep_stat:
            os.utime(self.image, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        return archive_db.file_sha256(self.image)

    def test_an_unchanged_file_verifies(self):
        report = self.db.verify_frame(self.frame["id"])
        self.assertEqual(report["status"], "ok")
        self.assertEqual(report["actual"], self.recorded)
        frame = self.db.frame(self.frame["id"], verify=False)
        self.assertEqual(frame["status"], "ok")
        self.assertIsNotNone(frame["verified_at"])

    def test_reading_a_changed_frame_reports_the_mismatch(self):
        new = self.change_bytes()

        frame = self.db.frame(self.frame["id"])  # read verifies by default

        self.assertEqual(frame["status"], "changed")
        self.assertEqual(
            frame["verification"],
            {
                "frame_id": self.frame["id"],
                "path": str(self.image),
                "status": "changed",
                "expected": self.recorded,
                "actual": new,
            },
        )
        self.assertEqual(frame["sha256"], self.recorded)  # never silently replaced

    def test_a_change_that_keeps_size_and_time_is_still_caught_on_read(self):
        self.change_bytes(keep_stat=True)
        self.assertEqual(self.db.verify_frame(self.frame["id"])["status"], "changed")

    def test_ingest_reports_a_changed_file_and_keeps_the_recorded_checksum(self):
        self.change_bytes()
        report = self.db.ingest_folder(self.roll)
        self.assertEqual(report["changed"], [str(self.image)])
        self.assertEqual(report["unchanged"], 0)
        frame = self.db.frame(self.frame["id"], verify=False)
        self.assertEqual((frame["status"], frame["sha256"]), ("changed", self.recorded))
        before = dump(self.db_path)
        self.assertEqual(self.db.ingest_folder(self.roll)["changed"], [str(self.image)])
        self.assertEqual(dump(self.db_path), before)  # reporting again changes nothing

    def test_a_missing_file_is_reported_and_its_row_kept(self):
        self.db.set_rating(self.frame["id"], 4)
        self.image.unlink()
        self.assertEqual(self.db.verify_frame(self.frame["id"])["status"], "missing")
        report = self.db.ingest_folder(self.roll)
        self.assertEqual(report["missing"], [str(self.image)])
        self.assertEqual(len(self.db.frames()), 1)
        self.assertEqual(self.db.rating(self.frame["id"])["stars"], 4)

    def test_a_file_that_comes_back_unchanged_is_ok_again(self):
        data = self.image.read_bytes()
        self.image.unlink()
        self.db.ingest_folder(self.roll)
        self.image.write_bytes(data)
        report = self.db.ingest_folder(self.roll)
        self.assertEqual(report["unchanged"], 1)
        self.assertEqual(self.db.frame(self.frame["id"], verify=False)["status"], "ok")

    def test_accepting_the_change_records_the_new_checksum(self):
        new = self.change_bytes()
        self.db.verify_frame(self.frame["id"])
        self.assertEqual(self.db.accept_current_checksum(self.frame["id"]), new)
        frame = self.db.frame(self.frame["id"])
        self.assertEqual((frame["status"], frame["sha256"]), ("ok", new))

    def test_verify_roll_reports_every_frame(self):
        make_image(self.roll / "f02.tiff", (1, 1, 1))
        self.db.ingest_folder(self.roll)
        self.change_bytes()
        reports = self.db.verify_roll(self.frame["roll_id"])
        self.assertEqual(
            [(Path(r["path"]).name, r["status"]) for r in reports],
            [("f01.tiff", "changed"), ("f02.tiff", "ok")],
        )


class NeverModifiesAFileTests(_ArchiveCase):
    """Ingest, read, verify and every decision leave the files' bytes and times alone."""

    def test_no_file_is_written(self):
        make_image(self.roll / "a.tiff")
        make_image(self.roll / "b.png")
        recipe_module.save_sidecar(recipe_module.Recipe(), self.roll / "a.tiff")
        before = snapshot(self.roll)
        db = self.open()
        db.ingest_folder(self.roll, project="P")
        db.ingest_folder(self.roll)
        for frame in db.frames():
            db.frame(frame["id"])
            db.set_rating(frame["id"], 2)
            db.set_label(frame["id"], "blue")
            db.add_tag(frame["id"], "t")
            db.remove_tag(frame["id"], "t")
            db.record_capture(frame["id"], device="d")
            db.accept_current_checksum(frame["id"])
        db.verify_roll(db.rolls()[0]["id"])
        self.assertEqual(snapshot(self.roll), before)
        self.assertEqual(sorted(p.name for p in self.roll.iterdir()), sorted(before))


class DecisionTests(_ArchiveCase):
    """Ratings, colour labels and tags."""

    def setUp(self):
        super().setUp()
        make_image(self.roll / "a.tiff")
        self.db = self.open()
        self.db.ingest_folder(self.roll)
        self.frame = self.db.frames()[0]["id"]

    def test_ratings_labels_and_tags_persist_across_reopening(self):
        self.db.set_rating(self.frame, 5)
        self.db.set_label(self.frame, "purple")
        self.db.set_rating(self.frame, 4)  # keeps the label
        self.db.add_tag(self.frame, "Band")
        self.db.add_tag(self.frame, "band")  # the same tag
        self.db.add_tag(self.frame, "Live")
        self.db.close()
        db = self.open()
        self.assertEqual(db.rating(self.frame), {"stars": 4, "label": "purple"})
        self.assertEqual(db.tags(self.frame), ["Band", "Live"])
        db.set_label(self.frame, None)
        db.remove_tag(self.frame, "BAND")
        self.assertEqual(db.rating(self.frame), {"stars": 4, "label": None})
        self.assertEqual(db.tags(self.frame), ["Live"])

    def test_an_unrated_frame_reads_zero_stars_and_no_label(self):
        self.assertEqual(self.db.rating(self.frame), {"stars": 0, "label": None})

    def test_projects_hold_rolls(self):
        project = self.db.add_project("Band 2026")
        self.assertEqual(self.db.add_project(" Band 2026 "), project)
        roll = self.db.rolls()[0]["id"]
        self.db.set_roll_project(roll, project)
        self.assertEqual([r["id"] for r in self.db.rolls(project)], [roll])
        self.db.set_roll_project(roll, None)
        self.assertEqual(self.db.rolls(project), [])


class ValueErrorContractTests(_ArchiveCase):
    """Bad parameters raise ValueError and write nothing."""

    def test_bad_parameters_raise_value_error(self):
        make_image(self.roll / "a.tiff")
        db = self.open()
        db.ingest_folder(self.roll)
        frame = db.frames()[0]["id"]
        before = dump(self.db_path)
        bad_calls = [
            lambda: db.ingest_folder(self.tmp / "no-such-folder"),
            lambda: db.ingest_folder(self.roll / "a.tiff"),
            lambda: db.ingest_folder(""),
            lambda: db.ingest_folder(None),
            lambda: db.ingest_folder(self.roll, project=""),
            lambda: db.ingest_folder(self.roll, roll_name=" "),
            lambda: db.set_rating(frame, 6),
            lambda: db.set_rating(frame, -1),
            lambda: db.set_rating(frame, 2.5),
            lambda: db.set_rating(frame, True),
            lambda: db.set_rating(999, 3),
            lambda: db.set_label(frame, "magenta"),
            lambda: db.set_label(999, "red"),
            lambda: db.add_tag(frame, ""),
            lambda: db.add_tag(999, "x"),
            lambda: db.add_project("  "),
            lambda: db.frame(0),
            lambda: db.frame("1"),
            lambda: db.frame(999),
            lambda: db.verify_frame(999),
            lambda: db.accept_current_checksum(999),
            lambda: db.record_capture(frame, device=5),
            lambda: db.record_capture(frame, scan_settings=[1]),
            lambda: db.record_capture(frame, scan_settings={"x": object()}),
            lambda: db.record_capture(999, device="d"),
            lambda: db.set_roll_project(1, 999),
            lambda: db.set_roll_project(999, None),
            lambda: db.frames_with_sha256(None),
        ]
        for index, call in enumerate(bad_calls):
            with self.subTest(index=index):
                with self.assertRaises(ValueError):
                    call()
        self.assertEqual(dump(self.db_path), before)

    def test_a_folder_as_the_archive_path_is_refused(self):
        with self.assertRaises(ValueError):
            archive_db.open_archive(self.roll)

    def test_the_default_path_is_in_the_user_data_folder(self):
        with mock.patch.dict(os.environ, {"XDG_DATA_HOME": "/somewhere/data"}):
            self.assertEqual(
                archive_db.default_path(), Path("/somewhere/data/lumenosity/archive.db")
            )
        with mock.patch.dict(os.environ, {"XDG_DATA_HOME": ""}):
            self.assertEqual(
                archive_db.default_path(),
                Path.home() / ".local" / "share" / "lumenosity" / "archive.db",
            )


class LockingTests(_ArchiveCase):
    """Luz's #292 review: the write lock is held only for the writes, so
    another connection is never told "database is locked" while a roll is
    hashed; reading a frame writes only when its status changed; a
    whole-roll check commits once; migrations take turns; and SQLite's own
    failures keep the ValueError contract."""

    def setUp(self):
        super().setUp()
        make_image(self.roll / "a.tiff", (10, 20, 30))
        self.db = self.open()
        self.db.ingest_folder(self.roll)
        self.frame_id = self.db.frames()[0]["id"]

    def other_connection(self, wait_ms=100):
        """A second connection to the same archive that gives up quickly."""
        other = self.open()
        other._conn.execute(f"PRAGMA busy_timeout = {int(wait_ms)}")
        return other

    def hold_write_lock(self):
        holder = sqlite3.connect(str(self.db_path), isolation_level=None)
        self.addCleanup(holder.close)
        holder.execute("BEGIN IMMEDIATE")
        self.addCleanup(lambda: holder.in_transaction and holder.execute("ROLLBACK"))
        return holder

    def test_frames_can_be_read_and_rated_while_a_roll_is_hashed(self):
        roll2 = self.tmp / "roll2"
        roll2.mkdir()
        for index in range(3):
            make_image(roll2 / f"b{index}.tiff", (index * 40, 90, 160))
        other = self.other_connection()
        real_sha256 = archive_db.file_sha256
        seen = []

        def hashing(path):
            # In the middle of hashing roll 2, another connection reads
            # (and so verifies) a frame, rates it and tags it.
            if Path(path).parent == roll2 and not seen:
                seen.append(path)
                self.assertEqual(other.frame(self.frame_id)["status"], "ok")
                other.set_rating(self.frame_id, 4)
                other.add_tag(self.frame_id, "picked")
            return real_sha256(path)

        with mock.patch.object(archive_db, "file_sha256", side_effect=hashing):
            report = self.db.ingest_folder(roll2)

        self.assertTrue(seen)
        self.assertEqual(len(report["added"]), 3)
        self.assertEqual(self.db.rating(self.frame_id)["stars"], 4)
        self.assertEqual(self.db.tags(self.frame_id), ["picked"])

    def test_reading_an_unchanged_frame_writes_nothing(self):
        self.db.verify_roll(self.db.frames()[0]["roll_id"])
        before = dump(self.db_path)
        self.hold_write_lock()  # a write would now fail with "locked"
        self.db._conn.execute("PRAGMA busy_timeout = 100")

        frame = self.db.frame(self.frame_id)

        self.assertEqual(frame["verification"]["status"], "ok")
        self.assertEqual(dump(self.db_path), before)

    def test_a_status_change_is_still_recorded(self):
        (self.roll / "a.tiff").unlink()
        report = self.db.verify_frame(self.frame_id)
        self.assertEqual(report["status"], "missing")
        self.assertEqual(self.db.frame(self.frame_id, verify=False)["status"], "missing")

    def test_a_whole_roll_check_commits_once(self):
        for index in range(4):
            make_image(self.roll / f"c{index}.tiff", (index * 50, 10, 10))
        self.db.ingest_folder(self.roll)
        (self.roll / "c0.tiff").unlink()
        roll_id = self.db.frames()[0]["roll_id"]
        statements = []
        self.db._conn.set_trace_callback(statements.append)
        self.addCleanup(self.db._conn.set_trace_callback, None)

        reports = self.db.verify_roll(roll_id)

        self.assertEqual(len(reports), 5)
        self.assertEqual(sum(1 for sql in statements if sql.strip().upper() == "COMMIT"), 1)
        frames = {f["path"]: f for f in self.db.frames(roll_id)}
        self.assertEqual(frames[str(self.roll / "c0.tiff")]["status"], "missing")
        self.assertTrue(all(f["verified_at"] for f in frames.values()))

    def test_two_connections_creating_an_archive_at_once_take_turns(self):
        path = self.tmp / "new.db"
        first = sqlite3.connect(str(path), isolation_level=None)
        second = sqlite3.connect(str(path), isolation_level=None)
        self.addCleanup(first.close)
        self.addCleanup(second.close)
        real_version = archive_db._schema_version
        raced = []

        def version(conn):
            result = real_version(conn)
            # The second connection reads the version outside a
            # transaction: let the first create the whole archive then.
            if conn is second and not conn.in_transaction and not raced:
                raced.append(True)
                archive_db.migrate(first)
            return result

        with mock.patch.object(archive_db, "_schema_version", side_effect=version):
            reached = archive_db.migrate(second)

        self.assertEqual(reached, archive_db.SCHEMA_VERSION)
        self.assertEqual(archive_db.migrate(first), archive_db.SCHEMA_VERSION)

    def test_a_locked_archive_raises_a_value_error(self):
        self.hold_write_lock()
        self.db._conn.execute("PRAGMA busy_timeout = 100")
        with self.assertRaises(archive_db.ArchiveDatabaseError) as caught:
            self.db.set_rating(self.frame_id, 3)
        self.assertIsInstance(caught.exception, ValueError)
        self.assertIsInstance(caught.exception.__cause__, sqlite3.OperationalError)
        self.assertFalse(self.db._conn.in_transaction)

    def test_the_real_error_survives_when_sqlite_already_ended_the_transaction(self):
        # A full disk makes SQLite roll back on its own; a second ROLLBACK
        # used to replace the real error with "no transaction is active".
        class DiskFull(Exception):
            pass

        with self.assertRaises(DiskFull):
            with self.db._transaction() as conn:
                conn.execute("ROLLBACK")
                raise DiskFull()
        self.db.set_rating(self.frame_id, 2)  # the connection still works
        self.assertEqual(self.db.rating(self.frame_id)["stars"], 2)


if __name__ == "__main__":
    unittest.main()
