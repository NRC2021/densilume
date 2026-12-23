"""Issue #335 — fold an accidentally created roll into the roll it came from
(``ArchiveDB.fold_roll`` in ``studio/archive_db.py``).

A renamed or moved roll folder that is ingested before the old roll is
re-linked (#316) becomes a second roll. Folding that accidental roll into
the original leaves one roll on the folder, with the original's ratings,
labels and tags. The acceptance list of #335, one test each in
``FoldTests``:

- after a folder rename and a re-index, folding the new roll into the
  original leaves one roll on that folder, with the original's ratings,
  labels and tags on its frames;
- a rating, label or tag given only to the accidental roll's frames
  survives the fold; where both rolls have one, the original's wins;
- no file on disk is written, moved or deleted;
- folding a roll into itself, or into a roll whose frames don't match,
  raises ValueError and leaves the index unchanged.

Plus, in ``FoldEdgeTests``: changed, missing and unread files (reported,
recorded checksums kept), the retired roll's record in ``folded_rolls``,
a call with the two rolls swapped, the all-or-nothing transaction,
hashing with no lock held, a fold refused when the new roll changes
while its files are hashed, folding twice, and the ValueError contract.
``FoldMigrationTests``: a version-2 archive opens as version 3 with every
row intact. Every archive and config path points into a scratch folder.
Headless: no GTK, no scanner.

Issue: https://github.com/NRC2021/densilume/issues/335

Run from the repo root:

    python3 -m unittest tests.test_archive_fold -v
"""

import os
import shutil
import sqlite3
import sys
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from studio import archive_db  # noqa: E402
from tests.test_archive_db import (  # noqa: E402
    _ArchiveCase, dump, make_image, make_v1_archive, snapshot,
)
from tests.test_archive_relink import _RelinkCase  # noqa: E402


class _FoldCase(_RelinkCase):
    """The rated, labelled and tagged roll of #316's tests, plus a fourth
    frame with no decisions; then its folder is renamed and ingested again,
    which makes the accidental second roll."""

    def setUp(self):
        super().setUp()
        # No archive or config path may reach the real ones.
        env = mock.patch.dict(os.environ, {
            "XDG_DATA_HOME": str(self.tmp / "data"),
            "XDG_CONFIG_HOME": str(self.tmp / "config"),
        })
        env.start()
        self.addCleanup(env.stop)
        make_image(self.roll / "f05.tiff", (15, 25, 35))
        self.db.ingest_folder(self.roll)
        self.ids = {Path(f["path"]).name: f["id"] for f in self.db.frames(self.roll_id)}
        self.sha = {Path(f["path"]).name: f["sha256"] for f in self.db.frames(self.roll_id)}

    def make_accidental_roll(self, before_ingest=None):
        """Rename the roll's folder and ingest it again: today a NEW roll.
        ``before_ingest(new)`` runs between the two. Returns the new folder."""
        self.new = self.rename_roll()
        if before_ingest is not None:
            before_ingest(self.new)
        self.accidental_id = self.db.ingest_folder(self.new)["roll_id"]
        self.assertNotEqual(self.accidental_id, self.roll_id)
        self.accidental = {
            Path(f["path"]).name: f["id"] for f in self.db.frames(self.accidental_id)
        }
        return self.new

    def decisions_of(self, frame_id):
        return self.db.rating(frame_id), self.db.tags(frame_id)


class FoldTests(_FoldCase):
    """The four acceptance checks of #335."""

    def test_folding_the_new_roll_leaves_one_roll_with_the_originals_decisions(self):
        roll_before = self.db.rolls()[0]
        new = self.make_accidental_roll()
        self.assertEqual(len(self.db.rolls()), 2)
        # Today, before the fold: the folder belongs to the new roll and
        # #316's re-link is refused (one roll per folder).
        with self.assertRaises(ValueError):
            self.db.relink_roll(self.roll_id, new)

        report = self.db.fold_roll(self.accidental_id, self.roll_id)

        self.assertEqual(report["roll_id"], self.roll_id)
        self.assertEqual(report["folded_roll_id"], self.accidental_id)
        self.assertEqual((report["folder"], report["old_folder"]), (str(new), str(self.roll)))
        names = sorted(self.ids)
        self.assertEqual(report["merged"], [str(new / name) for name in names])
        self.assertEqual(report["ok"], [str(new / name) for name in names])
        self.assertEqual(report["conflicts"], [])
        # One roll, on the new folder, keeping its id, name, project and age.
        rolls = self.db.rolls()
        self.assertEqual(len(rolls), 1)
        for key in ("id", "name", "project_id", "created_at"):
            self.assertEqual(rolls[0][key], roll_before[key])
        self.assertEqual(rolls[0]["folder"], str(new))
        # Every frame is the original's, at its new path, with its decisions.
        frames = self.db.frames()
        self.assertEqual(sorted(f["id"] for f in frames), sorted(self.ids.values()))
        self.assertEqual({f["roll_id"] for f in frames}, {self.roll_id})
        self.assertEqual({f["status"] for f in frames}, {"ok"})
        for name, (rating, tags) in self.decisions.items():
            with self.subTest(frame=name):
                frame = self.frame_by_name(name)
                self.assertEqual(frame["path"], str(new / name))
                self.assertEqual(frame["sha256"], self.sha[name])
                self.assertEqual(self.decisions_of(self.ids[name]),
                                 (rating, sorted(tags, key=str.lower)))
        self.assertIsNotNone(self.frame_by_name("f01.tiff")["recipe_hash"])
        # The folder IS the original roll now: ingesting it changes nothing.
        before = dump(self.db_path)
        again = self.db.ingest_folder(new)
        self.assertEqual((again["roll_id"], again["added"]), (self.roll_id, []))
        self.assertEqual(dump(self.db_path), before)

    def test_values_only_the_accidental_roll_holds_survive_and_the_originals_win(self):
        def new_file(new):
            make_image(new / "f06.tiff", (5, 6, 7))  # a file only the new roll has

        new = self.make_accidental_roll(before_ingest=new_file)
        a = self.accidental
        # f01: the original has 5 stars, red, Band + Live.
        self.db.set_rating(a["f01.tiff"], 3)
        self.db.set_label(a["f01.tiff"], "green")
        self.db.add_tag(a["f01.tiff"], "live")  # the same tag, another case
        self.db.add_tag(a["f01.tiff"], "Encore")
        # f02: the original has 2 stars, no label, Reject?.
        self.db.set_label(a["f02.tif"], "purple")
        self.db.add_tag(a["f02.tif"], "Keeper")
        # f03: the original has no stars and blue.
        self.db.set_rating(a["f03.png"], 4)
        self.db.set_label(a["f03.png"], "yellow")
        # f05: the original holds nothing at all.
        self.db.set_rating(a["f05.tiff"], 1)
        self.db.set_label(a["f05.tiff"], "green")
        self.db.add_tag(a["f05.tiff"], "Dust")
        # f06: only the new roll has the frame.
        self.db.set_rating(a["f06.tiff"], 4)
        self.db.add_tag(a["f06.tiff"], "New")

        report = self.db.fold_roll(self.accidental_id, self.roll_id)

        expected = {
            "f01.tiff": ({"stars": 5, "label": "red"}, ["Band", "Encore", "Live"]),
            "f02.tif": ({"stars": 2, "label": "purple"}, ["Keeper", "Reject?"]),
            "f03.png": ({"stars": 4, "label": "blue"}, []),
            "f05.tiff": ({"stars": 1, "label": "green"}, ["Dust"]),
        }
        for name, decisions in expected.items():
            with self.subTest(frame=name):
                self.assertEqual(self.decisions_of(self.ids[name]), decisions)
        # The frame only the new roll had joins the original roll, keeping
        # its id and its decisions.
        moved = self.db.frame(a["f06.tiff"], verify=False)
        self.assertEqual((moved["roll_id"], moved["path"]), (self.roll_id, str(new / "f06.tiff")))
        self.assertEqual(self.decisions_of(a["f06.tiff"]), ({"stars": 4, "label": None}, ["New"]))
        self.assertEqual(report["moved"], [str(new / "f06.tiff")])
        # Every value the original's won over is reported.
        self.assertEqual(
            [(c["path"], c["field"], c["kept"], c["dropped"]) for c in report["conflicts"]],
            [
                (str(new / "f01.tiff"), "stars", 5, 3),
                (str(new / "f01.tiff"), "label", "red", "green"),
                (str(new / "f03.png"), "label", "blue", "yellow"),
            ],
        )
        self.assertEqual(report["conflicts"][0]["frame_id"], self.ids["f01.tiff"])
        self.assertEqual(len(self.db.frames()), 5)

    def test_no_file_on_disk_is_written_moved_or_deleted(self):
        # A copy (the old folder still exists), with a changed file, a
        # missing one, a new one and a stray non-image: every branch runs.
        copy = self.tmp / "roll1-copy"
        shutil.copytree(self.roll, copy, copy_function=shutil.copy2)
        self.flip_last_byte(copy / "f02.tif")
        (copy / "f03.png").unlink()
        make_image(copy / "f06.tiff", (1, 2, 3))
        (copy / "notes.txt").write_text("not a scan")
        accidental = self.db.ingest_folder(copy)["roll_id"]
        self.db.set_rating(self.db.frames(accidental)[0]["id"], 4)

        def outside_the_archive():
            return sorted(p.name for p in self.tmp.iterdir() if not p.name.startswith("archive.db"))

        old_before, copy_before = snapshot(self.roll), snapshot(copy)
        listing = outside_the_archive()

        report = self.db.fold_roll(accidental, self.roll_id)
        self.db.verify_roll(self.roll_id)

        self.assertEqual(snapshot(self.roll), old_before)
        self.assertEqual(snapshot(copy), copy_before)
        self.assertEqual(sorted(p.name for p in self.roll.iterdir()), sorted(old_before))
        self.assertEqual(sorted(p.name for p in copy.iterdir()), sorted(copy_before))
        self.assertEqual(outside_the_archive(), listing)
        self.assertEqual(report["changed"], [str(copy / "f02.tif")])
        self.assertEqual(report["missing"], [str(copy / "f03.png")])
        self.assertEqual(report["moved"], [str(copy / "f06.tiff")])

        # A moved folder (no copy left behind) too.
        roll2 = self.tmp / "roll2"
        roll2.mkdir()
        make_image(roll2 / "g01.tiff", (90, 90, 90))
        second = self.db.ingest_folder(roll2)["roll_id"]
        moved = self.tmp / "elsewhere" / "roll2"
        moved.parent.mkdir()
        os.rename(roll2, moved)
        accidental = self.db.ingest_folder(moved)["roll_id"]
        moved_before = snapshot(moved)
        self.db.fold_roll(accidental, second)
        self.assertEqual(snapshot(moved), moved_before)
        self.assertFalse(roll2.exists())

    def test_folding_into_itself_or_a_roll_whose_frames_dont_match_is_refused(self):
        new = self.make_accidental_roll()
        stranger = self.tmp / "stranger"
        stranger.mkdir()
        make_image(stranger / "other.tiff", (9, 9, 9))
        stranger_id = self.db.ingest_folder(stranger)["roll_id"]
        empty = self.tmp / "empty"
        empty.mkdir()
        empty_id = self.db.ingest_folder(empty)["roll_id"]
        self.db.set_rating(self.accidental["f01.tiff"], 1)
        before = dump(self.db_path)
        before_files = snapshot(new)

        refused = [
            ("into itself", self.accidental_id, self.accidental_id),
            ("the original into itself", self.roll_id, self.roll_id),
            ("no file name in common", stranger_id, self.roll_id),
            ("no file name in common, the other way", self.accidental_id, stranger_id),
            ("an empty roll", empty_id, self.roll_id),
            ("into an empty roll", self.accidental_id, empty_id),
        ]
        for label, roll_id, into_roll_id in refused:
            with self.subTest(label):
                with self.assertRaises(ValueError):
                    self.db.fold_roll(roll_id, into_roll_id)
                self.assertEqual(dump(self.db_path), before)
        self.assertEqual(snapshot(new), before_files)


class FoldEdgeTests(_FoldCase):
    """What the issue left open, and the store's usual guarantees."""

    def test_the_roll_keeps_its_project_or_takes_the_new_rolls(self):
        # The original is in "Band 2026". A new roll filed elsewhere loses
        # its project to the original's, and that is reported.
        copy = self.tmp / "roll1-copy"
        shutil.copytree(self.roll, copy, copy_function=shutil.copy2)
        band = self.db.rolls()[0]["project_id"]
        filed = self.db.ingest_folder(copy, project="Family")["roll_id"]
        family = next(r for r in self.db.rolls() if r["id"] == filed)["project_id"]

        report = self.db.fold_roll(filed, self.roll_id)

        self.assertEqual(self.db.rolls()[0]["project_id"], band)
        self.assertEqual(report["conflicts"], [{
            "frame_id": None, "path": str(copy), "field": "project",
            "kept": band, "dropped": family,
        }])
        # An original in no project takes the new roll's.
        self.db.set_roll_project(self.roll_id, None)
        again = self.tmp / "roll1-again"
        shutil.copytree(copy, again, copy_function=shutil.copy2)
        filed = self.db.ingest_folder(again, project="Family")["roll_id"]

        report = self.db.fold_roll(filed, self.roll_id)

        roll = self.db.rolls()[0]
        self.assertEqual((roll["id"], roll["project_id"]), (self.roll_id, family))
        self.assertEqual(report["conflicts"], [])

    def test_a_file_changed_before_the_new_roll_was_made_is_reported_and_kept(self):
        new = self.make_accidental_roll(
            before_ingest=lambda new: self.flip_last_byte(new / "f02.tif")
        )

        report = self.db.fold_roll(self.accidental_id, self.roll_id)

        self.assertEqual(report["changed"], [str(new / "f02.tif")])
        frame = self.frame_by_name("f02.tif")
        self.assertEqual((frame["path"], frame["status"]), (str(new / "f02.tif"), "changed"))
        # The original's recorded checksum stays; the new roll's never
        # replaces it (only accept_current_checksum does).
        self.assertEqual(frame["sha256"], self.sha["f02.tif"])
        self.assertEqual(self.decisions_of(self.ids["f02.tif"]),
                         ({"stars": 2, "label": None}, ["Reject?"]))
        self.assertEqual(self.db.ingest_folder(new)["changed"], [str(new / "f02.tif")])

    def test_a_frame_the_new_folder_lacks_is_reported_missing_and_kept(self):
        new = self.make_accidental_roll(before_ingest=lambda new: (new / "f03.png").unlink())

        report = self.db.fold_roll(self.accidental_id, self.roll_id)

        self.assertEqual(report["missing"], [str(new / "f03.png")])
        self.assertNotIn(str(new / "f03.png"), report["merged"])
        frame = self.frame_by_name("f03.png")
        self.assertEqual((frame["path"], frame["status"]), (str(new / "f03.png"), "missing"))
        self.assertEqual(self.db.rating(self.ids["f03.png"]), {"stars": 0, "label": "blue"})
        self.assertEqual(len(self.db.frames()), 4)  # nothing deleted

    def test_a_file_the_new_roll_never_indexed_is_checked_like_a_re_link(self):
        # f03 was away when the new folder was ingested and is back now.
        saved = self.tmp / "f03-saved.png"

        def away(new):
            os.rename(new / "f03.png", saved)

        new = self.make_accidental_roll(before_ingest=away)
        os.rename(saved, new / "f03.png")

        report = self.db.fold_roll(self.accidental_id, self.roll_id)

        self.assertIn(str(new / "f03.png"), report["ok"])
        self.assertNotIn(str(new / "f03.png"), report["merged"])
        self.assertEqual(self.frame_by_name("f03.png")["status"], "ok")

    def test_an_unreadable_file_is_reported_and_its_frame_marked_missing(self):
        new = self.make_accidental_roll()
        real_sha256 = archive_db.file_sha256

        def hashing(path):
            if Path(path).name == "f01.tiff":
                raise PermissionError(13, "Permission denied", str(path))
            return real_sha256(path)

        with mock.patch.object(archive_db, "file_sha256", side_effect=hashing):
            report = self.db.fold_roll(self.accidental_id, self.roll_id)

        self.assertEqual(report["unreadable"], [str(new / "f01.tiff")])
        frame = self.frame_by_name("f01.tiff")
        self.assertEqual((frame["path"], frame["status"]), (str(new / "f01.tiff"), "missing"))
        self.assertEqual(frame["sha256"], self.sha["f01.tiff"])
        self.assertEqual(self.db.rating(self.ids["f01.tiff"])["stars"], 5)

    def test_the_retired_roll_is_kept_on_record(self):
        new = self.make_accidental_roll()
        accidental_roll = next(r for r in self.db.rolls() if r["id"] == self.accidental_id)
        accidental_frames = {f["id"]: f for f in self.db.frames(self.accidental_id)}
        self.db.set_rating(self.accidental["f01.tiff"], 3)
        self.db.add_tag(self.accidental["f01.tiff"], "Encore")
        self.assertEqual(self.db.folded_rolls(), [])

        self.db.fold_roll(self.accidental_id, self.roll_id)

        self.assertNotIn(self.accidental_id, [r["id"] for r in self.db.rolls()])
        records = self.db.folded_rolls()
        self.assertEqual(records, self.db.folded_rolls(self.roll_id))
        self.assertEqual(len(records), 1)
        record = records[0]
        self.assertEqual((record["roll_id"], record["into_roll_id"]),
                         (self.accidental_id, self.roll_id))
        self.assertTrue(record["folded_at"])
        # The whole retired roll as it was: its row, every frame's row, and
        # each frame's rating and tags, including the 3 stars the
        # original's 5 won over.
        kept = record["record"]
        self.assertEqual(kept["roll"], accidental_roll)
        self.assertEqual(kept["old_folder"], str(self.roll))
        frames = {f["id"]: f for f in kept["frames"]}
        self.assertEqual(set(frames), set(accidental_frames))
        f01 = frames[self.accidental["f01.tiff"]]
        self.assertEqual({k: f01[k] for k in accidental_frames[f01["id"]]},
                         accidental_frames[f01["id"]])
        self.assertEqual((f01["rating"]["stars"], f01["rating"]["label"]), (3, None))
        self.assertEqual(f01["tags"], ["Encore"])
        self.assertEqual((f01["outcome"], f01["into_frame_id"]), ("merged", self.ids["f01.tiff"]))
        self.assertIsNone(frames[self.accidental["f02.tif"]]["rating"])
        self.assertEqual(kept["conflicts"][0]["dropped"], 3)
        self.assertEqual(self.db.folded_rolls(self.accidental_id), [])
        self.assertTrue(new.is_dir())

    def test_swapping_the_two_rolls_is_refused_when_the_old_folder_is_gone(self):
        # The original's folder no longer exists after the rename: it
        # cannot take over the new roll's frames.
        self.make_accidental_roll()
        before = dump(self.db_path)
        with self.assertRaises(ValueError):
            self.db.fold_roll(self.roll_id, self.accidental_id)
        self.assertEqual(dump(self.db_path), before)

    def test_a_failure_part_way_writes_nothing(self):
        self.make_accidental_roll(
            before_ingest=lambda new: make_image(new / "f06.tiff", (5, 6, 7))
        )
        self.db.set_rating(self.accidental["f05.tiff"], 3)
        self.db.add_tag(self.accidental["f01.tiff"], "Encore")
        before = dump(self.db_path)

        # Each step refused in turn, from the first write to the last: the
        # archive comes back byte for byte every time.
        steps = [
            ("copying a rating", sqlite3.SQLITE_INSERT, "ratings"),
            ("copying a tag", sqlite3.SQLITE_INSERT, "frame_tags"),
            ("retiring a frame", sqlite3.SQLITE_DELETE, "frames"),
            ("moving a frame", sqlite3.SQLITE_UPDATE, "frames"),
            ("retiring the roll", sqlite3.SQLITE_DELETE, "rolls"),
            ("taking over the folder", sqlite3.SQLITE_UPDATE, "rolls"),
            ("keeping the record", sqlite3.SQLITE_INSERT, "folded_rolls"),
        ]
        for label, refused_action, refused_table in steps:
            with self.subTest(label):
                def deny(action, table, column, database, trigger):
                    if action == refused_action and table == refused_table:
                        return sqlite3.SQLITE_DENY
                    return sqlite3.SQLITE_OK

                self.db._conn.set_authorizer(deny)
                try:
                    with self.assertRaises(archive_db.ArchiveDatabaseError):
                        self.db.fold_roll(self.accidental_id, self.roll_id)
                finally:
                    self.db._conn.set_authorizer(None)
                self.assertFalse(self.db._conn.in_transaction)
                self.assertEqual(dump(self.db_path), before)
        # And with nothing refused it still works.
        self.db.fold_roll(self.accidental_id, self.roll_id)
        self.assertEqual(len(self.db.rolls()), 1)

    def test_files_are_hashed_with_no_lock_held(self):
        self.make_accidental_roll()
        other = self.open()
        other._conn.execute("PRAGMA busy_timeout = 100")
        real_sha256 = archive_db.file_sha256
        seen = []

        def hashing(path):
            if not seen:
                seen.append(path)
                other.add_tag(self.accidental["f03.png"], "picked")  # fails if locked
            return real_sha256(path)

        with mock.patch.object(archive_db, "file_sha256", side_effect=hashing):
            self.db.fold_roll(self.accidental_id, self.roll_id)

        self.assertTrue(seen)
        # The tag given meanwhile, on the new roll's frame, was folded in.
        self.assertEqual(self.db.tags(self.ids["f03.png"]), ["picked"])

    def fold_racing(self, race, on_name=None):
        """Fold the new roll into the original while ``race()`` runs from
        inside the unlocked hashing, on the first file hashed (or the first
        named ``on_name``). The fold must be refused, writing nothing: the
        archive stays exactly as ``race`` left it."""
        real_sha256 = archive_db.file_sha256
        after_race = []

        def hashing(path):
            if not after_race and (on_name is None or Path(path).name == on_name):
                after_race.append(None)
                race()
                after_race[0] = dump(self.db_path)
            return real_sha256(path)

        with mock.patch.object(archive_db, "file_sha256", side_effect=hashing):
            with self.assertRaisesRegex(ValueError, "changed while its files were being checked"):
                self.db.fold_roll(self.accidental_id, self.roll_id)
        self.assertTrue(after_race)
        self.assertFalse(self.db._conn.in_transaction)
        self.assertEqual(dump(self.db_path), after_race[0])

    def other_connection(self):
        other = self.open()
        other._conn.execute("PRAGMA busy_timeout = 100")  # fails if the fold holds the lock
        return other

    def test_a_roll_re_linked_while_its_files_are_hashed_is_refused(self):
        self.make_accidental_roll()
        # Another connection moves the new roll to a third folder mid-hash.
        # Its f01 holds other bytes and the rest are absent, so recording
        # the hashes of the first folder there would call them ok.
        moved = self.tmp / "roll1-moved-again"
        moved.mkdir()
        make_image(moved / "f01.tiff", (200, 0, 0))
        other = self.other_connection()

        self.fold_racing(lambda: other.relink_roll(self.accidental_id, moved))

        # Tried again, the fold checks the folder the roll has now: the
        # changed file is reported, never accepted.
        report = self.db.fold_roll(self.accidental_id, self.roll_id)
        self.assertEqual(report["folder"], str(moved))
        self.assertEqual(report["ok"], [])
        self.assertEqual(report["changed"], [str(moved / "f01.tiff")])
        self.assertEqual(self.frame_by_name("f01.tiff")["sha256"], self.sha["f01.tiff"])
        recorded = {f["path"]: f["status"] for f in self.db.frames(self.roll_id)}
        checked = {r["path"]: r["status"] for r in self.db.verify_roll(self.roll_id)}
        self.assertEqual(recorded, checked)

    def test_a_file_ingested_into_the_roll_while_its_files_are_hashed_is_refused(self):
        # f05 was away when the new folder was ingested; another connection
        # puts it back and ingests it into the new roll mid-hash.
        saved = self.tmp / "f05-saved.tiff"
        new = self.make_accidental_roll(
            before_ingest=lambda new: os.rename(new / "f05.tiff", saved)
        )
        other = self.other_connection()

        def ingest_meanwhile():
            os.rename(saved, new / "f05.tiff")
            other.ingest_folder(new)

        self.fold_racing(ingest_meanwhile)

        report = self.db.fold_roll(self.accidental_id, self.roll_id)
        self.assertIn(str(new / "f05.tiff"), report["merged"])
        self.assertIn(str(new / "f05.tiff"), report["ok"])
        self.assertEqual(report["missing"], [])
        self.assertEqual(self.frame_by_name("f05.tiff")["status"], "ok")

    def test_a_file_changed_after_it_was_hashed_is_refused(self):
        new = self.make_accidental_roll()
        # f01 is hashed first; it grows while f02 is being hashed.
        self.fold_racing(
            lambda: (new / "f01.tiff").write_bytes((new / "f01.tiff").read_bytes() + b"\0"),
            on_name="f02.tif",
        )

        report = self.db.fold_roll(self.accidental_id, self.roll_id)
        self.assertEqual(report["changed"], [str(new / "f01.tiff")])
        self.assertEqual(self.frame_by_name("f01.tiff")["sha256"], self.sha["f01.tiff"])

    def test_a_roll_can_take_over_twice_and_then_be_folded_itself(self):
        new = self.make_accidental_roll()
        self.db.fold_roll(self.accidental_id, self.roll_id)
        # Renamed and ingested once more: a second accidental roll.
        again = self.tmp / "roll1-again"
        os.rename(new, again)
        second = self.db.ingest_folder(again)["roll_id"]

        report = self.db.fold_roll(second, self.roll_id)

        self.assertEqual([r["id"] for r in self.db.rolls()], [self.roll_id])
        self.assertEqual(report["folder"], str(again))
        self.assertEqual([r["roll_id"] for r in self.db.folded_rolls(self.roll_id)],
                         [self.accidental_id, second])
        for name, (rating, tags) in self.decisions.items():
            self.assertEqual(self.decisions_of(self.ids[name]),
                             (rating, sorted(tags, key=str.lower)))

        # A roll that took over others can itself be folded: here into a
        # copy's roll, which holds no decisions, so every value travels.
        copy = self.tmp / "roll1-copy"
        shutil.copytree(again, copy, copy_function=shutil.copy2)
        third = self.db.ingest_folder(copy)["roll_id"]
        third_ids = {Path(f["path"]).name: f["id"] for f in self.db.frames(third)}

        self.db.fold_roll(self.roll_id, third)

        rolls = self.db.rolls()
        self.assertEqual([(r["id"], r["folder"]) for r in rolls], [(third, str(again))])
        for name, (rating, tags) in self.decisions.items():
            self.assertEqual(self.decisions_of(third_ids[name]),
                             (rating, sorted(tags, key=str.lower)))
        self.assertEqual([r["roll_id"] for r in self.db.folded_rolls()],
                         [self.accidental_id, second, self.roll_id])

    def test_bad_parameters_raise_value_error(self):
        self.make_accidental_roll()
        before = dump(self.db_path)
        bad_calls = [
            lambda: self.db.fold_roll(0, self.roll_id),
            lambda: self.db.fold_roll("2", self.roll_id),
            lambda: self.db.fold_roll(True, self.roll_id),
            lambda: self.db.fold_roll(None, self.roll_id),
            lambda: self.db.fold_roll(self.accidental_id, 0),
            lambda: self.db.fold_roll(self.accidental_id, 1.0),
            lambda: self.db.fold_roll(999, self.roll_id),
            lambda: self.db.fold_roll(self.accidental_id, 999),
            lambda: self.db.folded_rolls(0),
            lambda: self.db.folded_rolls("1"),
        ]
        for index, call in enumerate(bad_calls):
            with self.subTest(index=index):
                with self.assertRaises(ValueError):
                    call()
        self.assertEqual(dump(self.db_path), before)


class FoldMigrationTests(_ArchiveCase):
    """A version-2 archive opens as version 3 with every row intact."""

    def test_a_v2_archive_opens_as_v3_with_every_row_and_value(self):
        make_v1_archive(self.db_path)
        frozen = {1: archive_db.MIGRATIONS[1], 2: archive_db.MIGRATIONS[2]}
        with archive_db.open_archive(self.db_path, migrations=frozen) as v2:
            self.assertEqual(v2.schema_version, 2)
            v2.set_rating(1, 4)
            v2.set_label(2, "red")
            v2.add_tag(3, "family")
        before = dump(self.db_path)
        self.assertNotIn("folded_rolls", before)

        db = self.open()

        self.assertEqual(db.schema_version, 3)
        self.assertEqual(archive_db.SCHEMA_VERSION, 3)
        after = dump(self.db_path)
        for table in ("projects", "rolls", "frames", "ratings", "tags", "frame_tags"):
            self.assertEqual(after[table], before[table])
        self.assertEqual(after["folded_rolls"], [])
        self.assertEqual(db.folded_rolls(), [])


if __name__ == "__main__":
    unittest.main()
