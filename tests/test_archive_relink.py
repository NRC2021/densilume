"""Issue #316 — re-link a renamed or moved roll folder, keeping its ratings
and tags (``ArchiveDB.relink_roll`` in ``studio/archive_db.py``).

The acceptance list of #316, one test each in ``RelinkTests``:

- a roll whose folder was renamed is re-linked to the new folder, and every
  frame keeps its stars, label and tags;
- re-linking creates no second roll and leaves no frame marked "missing";
- a file whose bytes changed during the move is reported as "changed" and
  keeps its recorded checksum;
- re-linking to a folder that is already another roll is refused with a
  ValueError, and nothing is written;
- no file in either folder is modified (bytes and modification times).

Plus, in ``RelinkEdgeTests``: what happens to a frame the new folder lacks
and to a file the roll never had (both reported, nothing added or
deleted), a folder holding none of the roll's files, an unreadable file,
the all-or-nothing transaction, hashing with no lock held, undoing a
re-link, the manual's promise that moving a folder back brings its old
roll back, and the ValueError contract. Headless: no GTK, no scanner.

Issue: https://github.com/NRC2021/densilume/issues/316

Run from the repo root:

    python3 -m unittest tests.test_archive_relink -v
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
from studio import recipe as recipe_module  # noqa: E402
from tests.test_archive_db import _ArchiveCase, dump, make_image, snapshot  # noqa: E402


class _RelinkCase(_ArchiveCase):
    """A rated, labelled and tagged three-frame roll in a project."""

    def setUp(self):
        super().setUp()
        make_image(self.roll / "f01.tiff", (10, 20, 30))
        make_image(self.roll / "f02.tif", (40, 50, 60))
        make_image(self.roll / "f03.png", (70, 80, 90))
        recipe_module.save_sidecar(
            recipe_module.exposure_to_recipe({"levels": (10, 1.2, 240)}), self.roll / "f01.tiff"
        )
        self.db = self.open()
        self.roll_id = self.db.ingest_folder(self.roll, project="Band 2026")["roll_id"]
        self.ids = {Path(f["path"]).name: f["id"] for f in self.db.frames(self.roll_id)}
        self.sha = {Path(f["path"]).name: f["sha256"] for f in self.db.frames(self.roll_id)}
        self.decisions = {
            "f01.tiff": ({"stars": 5, "label": "red"}, ["Band", "Live"]),
            "f02.tif": ({"stars": 2, "label": None}, ["Reject?"]),
            "f03.png": ({"stars": 0, "label": "blue"}, []),
        }
        for name, (rating, tags) in self.decisions.items():
            self.db.set_rating(self.ids[name], rating["stars"])
            self.db.set_label(self.ids[name], rating["label"])
            for tag in tags:
                self.db.add_tag(self.ids[name], tag)

    def rename_roll(self, new_name="roll1-renamed"):
        """Rename the roll's folder (a fixture this test owns), as a user would."""
        new = self.tmp / new_name
        os.rename(self.roll, new)
        return new

    def frame_by_name(self, name):
        return self.db.frame(self.ids[name], verify=False)

    def flip_last_byte(self, path):
        data = bytearray(path.read_bytes())
        data[-1] ^= 0xFF
        path.write_bytes(bytes(data))


class RelinkTests(_RelinkCase):
    """The five acceptance checks of #316."""

    def test_a_renamed_roll_keeps_every_frames_stars_label_and_tags(self):
        roll_before = self.db.rolls()[0]
        new = self.rename_roll()

        report = self.db.relink_roll(self.roll_id, new)

        self.assertEqual(report["roll_id"], self.roll_id)
        self.assertEqual(report["folder"], str(new))
        self.assertEqual(report["old_folder"], str(self.roll))
        self.assertEqual(
            sorted(report["ok"]), sorted(str(new / name) for name in self.decisions)
        )
        roll = self.db.rolls()[0]
        self.assertEqual(roll["folder"], str(new))
        # The roll keeps its name, project and creation time.
        for key in ("id", "name", "project_id", "created_at"):
            self.assertEqual(roll[key], roll_before[key])
        for name, (rating, tags) in self.decisions.items():
            with self.subTest(frame=name):
                frame = self.frame_by_name(name)
                self.assertEqual(frame["path"], str(new / name))
                self.assertEqual(frame["roll_id"], self.roll_id)
                self.assertEqual(self.db.rating(self.ids[name]), rating)
                self.assertEqual(self.db.tags(self.ids[name]), sorted(tags, key=str.lower))
        # The sidecar moved with its capture, so its hash still follows it.
        self.assertIsNotNone(self.frame_by_name("f01.tiff")["recipe_hash"])

    def test_relinking_creates_no_second_roll_and_leaves_no_frame_missing(self):
        new = self.rename_roll()
        # Today's behaviour before the re-link: the old roll reads "missing".
        self.db.verify_roll(self.roll_id)
        self.assertEqual({f["status"] for f in self.db.frames()}, {"missing"})

        report = self.db.relink_roll(self.roll_id, new)

        self.assertEqual([r["id"] for r in self.db.rolls()], [self.roll_id])
        self.assertEqual(report["missing"], [])
        self.assertEqual(len(self.db.frames()), 3)
        self.assertEqual({f["status"] for f in self.db.frames()}, {"ok"})
        self.assertTrue(all(f["verified_at"] for f in self.db.frames()))
        # The new folder IS the roll now: ingesting it changes nothing.
        before = dump(self.db_path)
        again = self.db.ingest_folder(new)
        self.assertEqual(again["roll_id"], self.roll_id)
        self.assertEqual(again["added"], [])
        self.assertEqual(dump(self.db_path), before)

    def test_a_file_changed_during_the_move_is_reported_and_keeps_its_checksum(self):
        new = self.rename_roll()
        self.flip_last_byte(new / "f02.tif")

        report = self.db.relink_roll(self.roll_id, new)

        self.assertEqual(report["changed"], [str(new / "f02.tif")])
        self.assertNotIn(str(new / "f02.tif"), report["ok"])
        frame = self.frame_by_name("f02.tif")
        self.assertEqual(frame["path"], str(new / "f02.tif"))
        self.assertEqual(frame["status"], "changed")
        self.assertEqual(frame["sha256"], self.sha["f02.tif"])  # never replaced on its own
        self.assertEqual(self.db.rating(self.ids["f02.tif"])["stars"], 2)
        self.assertEqual(self.db.tags(self.ids["f02.tif"]), ["Reject?"])
        # A later ingest still reports it and still keeps the recorded checksum.
        self.assertEqual(self.db.ingest_folder(new)["changed"], [str(new / "f02.tif")])
        self.assertEqual(self.frame_by_name("f02.tif")["sha256"], self.sha["f02.tif"])

    def test_relinking_to_another_rolls_folder_is_refused_and_nothing_is_written(self):
        other = self.tmp / "roll2"
        other.mkdir()
        make_image(other / "f01.tiff", (10, 20, 30))  # same name and bytes as roll 1's
        self.db.ingest_folder(other)
        before = dump(self.db_path)

        with self.assertRaises(ValueError):
            self.db.relink_roll(self.roll_id, other)
        self.assertEqual(dump(self.db_path), before)

        # The same through another spelling of the path, and after a rename.
        with self.assertRaises(ValueError):
            self.db.relink_roll(self.roll_id, str(other) + "/../roll2")
        self.rename_roll()
        with self.assertRaises(ValueError):
            self.db.relink_roll(self.roll_id, other)
        self.assertEqual(dump(self.db_path), before)

    def test_no_file_in_either_folder_is_modified(self):
        # A copy (both folders exist), with one changed file, one file
        # absent and one new file: every branch of the re-link runs.
        copy = self.tmp / "roll1-copy"
        shutil.copytree(self.roll, copy, copy_function=shutil.copy2)
        self.flip_last_byte(copy / "f02.tif")
        (copy / "f03.png").unlink()
        make_image(copy / "f04.tiff", (1, 2, 3))
        (copy / "notes.txt").write_text("not a scan")
        old_before, copy_before = snapshot(self.roll), snapshot(copy)

        report = self.db.relink_roll(self.roll_id, copy)
        self.db.verify_roll(self.roll_id)

        self.assertEqual(snapshot(self.roll), old_before)
        self.assertEqual(snapshot(copy), copy_before)
        self.assertEqual(sorted(p.name for p in self.roll.iterdir()), sorted(old_before))
        self.assertEqual(sorted(p.name for p in copy.iterdir()), sorted(copy_before))
        self.assertEqual(report["changed"], [str(copy / "f02.tif")])
        self.assertEqual(report["missing"], [str(copy / "f03.png")])
        self.assertEqual(report["new"], [str(copy / "f04.tiff")])

        # A moved folder too.
        moved = self.tmp / "elsewhere" / "roll1"
        moved.parent.mkdir()
        os.rename(self.roll, moved)
        moved_before = snapshot(moved)
        self.db.relink_roll(self.roll_id, moved)
        self.assertEqual(snapshot(moved), moved_before)


class RelinkEdgeTests(_RelinkCase):
    """What the issue left open, and the store's usual guarantees."""

    def test_a_frame_the_new_folder_lacks_is_reported_missing_and_kept(self):
        new = self.rename_roll()
        (new / "f03.png").unlink()  # lost in the move

        report = self.db.relink_roll(self.roll_id, new)

        self.assertEqual(report["missing"], [str(new / "f03.png")])
        self.assertEqual(len(self.db.frames()), 3)  # nothing deleted
        frame = self.frame_by_name("f03.png")
        # It now points where the roll expects it, so a later ingest of
        # the folder finds it when the file comes back.
        self.assertEqual((frame["path"], frame["status"]), (str(new / "f03.png"), "missing"))
        self.assertEqual(self.db.rating(self.ids["f03.png"]), {"stars": 0, "label": "blue"})
        make_image(new / "f03.png", (70, 80, 90))
        self.assertEqual(self.db.ingest_folder(new)["added"], [])
        self.assertEqual(self.frame_by_name("f03.png")["status"], "ok")

    def test_a_file_the_roll_never_had_is_reported_not_added(self):
        new = self.rename_roll()
        make_image(new / "f04.tiff", (1, 2, 3))

        report = self.db.relink_roll(self.roll_id, new)

        self.assertEqual(report["new"], [str(new / "f04.tiff")])
        self.assertEqual(len(self.db.frames()), 3)
        # The usual ingest of the roll's folder adds it, to the same roll.
        added = self.db.ingest_folder(new)
        self.assertEqual((added["roll_id"], added["added"]), (self.roll_id, [str(new / "f04.tiff")]))

    def test_a_file_renamed_in_the_move_is_not_matched_by_its_checksum_alone(self):
        new = self.rename_roll()
        os.rename(new / "f02.tif", new / "f02-renamed.tif")

        report = self.db.relink_roll(self.roll_id, new)

        self.assertEqual(report["missing"], [str(new / "f02.tif")])
        self.assertEqual(report["new"], [str(new / "f02-renamed.tif")])
        self.assertEqual(self.frame_by_name("f02.tif")["sha256"], self.sha["f02.tif"])

    def test_a_folder_holding_none_of_the_rolls_files_is_refused(self):
        stranger = self.tmp / "stranger"
        stranger.mkdir()
        make_image(stranger / "other.tiff", (9, 9, 9))
        empty = self.tmp / "empty"
        empty.mkdir()
        before = dump(self.db_path)
        for folder in (stranger, empty):
            with self.subTest(folder=folder.name):
                with self.assertRaises(ValueError):
                    self.db.relink_roll(self.roll_id, folder)
        self.assertEqual(dump(self.db_path), before)

    def test_relinking_to_the_rolls_own_folder_is_refused(self):
        before = dump(self.db_path)
        with self.assertRaises(ValueError):
            self.db.relink_roll(self.roll_id, self.roll)
        self.assertEqual(dump(self.db_path), before)

    def test_a_re_link_can_be_undone_by_re_linking_back(self):
        before = {f["id"]: f for f in self.db.frames()}
        copy = self.tmp / "roll1-copy"
        shutil.copytree(self.roll, copy, copy_function=shutil.copy2)
        self.db.relink_roll(self.roll_id, copy)
        self.db.relink_roll(self.roll_id, self.roll)
        after = {f["id"]: f for f in self.db.frames()}
        for frame_id, frame in before.items():
            for key in ("path", "sha256", "size", "mtime_ns", "status", "roll_id"):
                self.assertEqual(after[frame_id][key], frame[key])
        self.assertEqual(self.db.rolls()[0]["folder"], str(self.roll))

    def test_an_unreadable_file_is_reported_and_its_frame_marked_missing(self):
        new = self.rename_roll()
        real_sha256 = archive_db.file_sha256

        def hashing(path):
            if Path(path).name == "f01.tiff":
                raise PermissionError(13, "Permission denied", str(path))
            return real_sha256(path)

        with mock.patch.object(archive_db, "file_sha256", side_effect=hashing):
            report = self.db.relink_roll(self.roll_id, new)

        self.assertEqual(report["unreadable"], [str(new / "f01.tiff")])
        frame = self.frame_by_name("f01.tiff")
        self.assertEqual((frame["path"], frame["status"]), (str(new / "f01.tiff"), "missing"))
        self.assertEqual(frame["sha256"], self.sha["f01.tiff"])
        self.assertEqual(self.db.rating(self.ids["f01.tiff"])["stars"], 5)

    def test_a_failure_part_way_writes_nothing(self):
        new = self.rename_roll()
        before = dump(self.db_path)

        def deny_frame_updates(action, table, column, database, trigger):
            # The roll's folder is written first; refusing the frames'
            # update after it proves the two land together or not at all.
            if action == sqlite3.SQLITE_UPDATE and table == "frames":
                return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK

        self.db._conn.set_authorizer(deny_frame_updates)
        self.addCleanup(self.db._conn.set_authorizer, None)
        with self.assertRaises(archive_db.ArchiveDatabaseError):
            self.db.relink_roll(self.roll_id, new)
        self.db._conn.set_authorizer(None)

        self.assertFalse(self.db._conn.in_transaction)
        self.assertEqual(dump(self.db_path), before)

    def test_files_are_hashed_with_no_lock_held(self):
        new = self.rename_roll()
        other = self.open()
        other._conn.execute("PRAGMA busy_timeout = 100")
        real_sha256 = archive_db.file_sha256
        seen = []

        def hashing(path):
            if not seen:
                seen.append(path)
                other.add_tag(self.ids["f03.png"], "picked")  # fails if locked
            return real_sha256(path)

        with mock.patch.object(archive_db, "file_sha256", side_effect=hashing):
            self.db.relink_roll(self.roll_id, new)

        self.assertTrue(seen)
        self.assertEqual(self.db.tags(self.ids["f03.png"]), ["picked"])

    def test_moving_the_folder_back_brings_the_old_roll_back(self):
        # What the manual promises until re-linking reaches the app.
        new = self.rename_roll()
        second = self.db.ingest_folder(new)["roll_id"]  # today: a new roll
        self.assertNotEqual(second, self.roll_id)
        self.db.verify_roll(self.roll_id)
        os.rename(new, self.roll)

        report = self.db.ingest_folder(self.roll)

        self.assertEqual((report["roll_id"], report["added"]), (self.roll_id, []))
        self.assertEqual({f["status"] for f in self.db.frames(self.roll_id)}, {"ok"})
        for name, (rating, tags) in self.decisions.items():
            self.assertEqual(self.db.rating(self.ids[name]), rating)
            self.assertEqual(self.db.tags(self.ids[name]), sorted(tags, key=str.lower))

    def test_bad_parameters_raise_value_error(self):
        new = self.rename_roll()
        before = dump(self.db_path)
        bad_calls = [
            lambda: self.db.relink_roll(0, new),
            lambda: self.db.relink_roll("1", new),
            lambda: self.db.relink_roll(True, new),
            lambda: self.db.relink_roll(999, new),
            lambda: self.db.relink_roll(self.roll_id, self.tmp / "no-such-folder"),
            lambda: self.db.relink_roll(self.roll_id, new / "f01.tiff"),
            lambda: self.db.relink_roll(self.roll_id, ""),
            lambda: self.db.relink_roll(self.roll_id, None),
        ]
        for index, call in enumerate(bad_calls):
            with self.subTest(index=index):
                with self.assertRaises(ValueError):
                    call()
        self.assertEqual(dump(self.db_path), before)


if __name__ == "__main__":
    unittest.main()
