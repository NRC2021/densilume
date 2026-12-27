"""Issue #285 — scans never overwrite a name that differs only in letter case.

#193 and #286 stop a scan from writing over an earlier scan's files. On a
folder that ignores letter case (exFAT and FAT USB drives, NTFS mounted
without case, casefolded ext4) ``roll_exposure01.tiff`` and
``Roll_exposure01.tiff`` are one file, so the free-name check and the
batch counter compare names without regard to case there. A
case-sensitive folder keeps today's behaviour: ``roll`` and ``Roll`` are
different files on it (the issue's Assumption 1).

A real case-insensitive folder needs root to mount, so the tests use the
seam the code gives them:

- ``FolderIgnoresCaseTests`` — ``jobs._folder_ignores_case``, the
  read-only check of how a folder looks names up. On the real
  (case-sensitive) scratch folder it says no; with the filesystem's name
  lookup stubbed to fold case (``os.lstat`` resolving any spelling to the
  entry on disk, as a casefolding folder does) it says yes. It never
  writes into the folder.
- ``CaseInsensitiveNamingTests`` — with ``_folder_ignores_case`` stubbed
  to True: scanning ``roll`` next to ``Roll_exposure01.tiff`` takes the
  next free name, batch ``gig`` next to ``Gig_001.tiff`` continues at
  ``_002`` (the stored counter too), and Start Scan without a batch name
  picks ``roll_002`` next to ``Roll.tiff``. Scan Jobs (``run_jobs``) is
  checked end to end with the scanner stubbed.
- ``CaseSensitiveNamingTests`` — the same folders with the check stubbed
  to False (and unstubbed, on the real folder): today's names, unchanged.

The Preview window and Start Scan sessions are covered in
``tests/test_preview_window.py`` (``BatchSessionTests``,
``SplitScanSessionTests`` and ``ScanPageBatchTests``, the ``#285`` tests).

Issue: https://github.com/NRC2021/densilume/issues/285

Run from the repo root:

    python3 -m unittest tests.test_case_insensitive_names -v
"""

import os
import sys
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from studio import jobs  # noqa: E402
from studio.export import reserve_batch_index  # noqa: E402
from tests.test_jobs import (  # noqa: E402
    _JobsTestCase,
    make_exposure,
    write_frame_tiff,
)

_REAL_LSTAT = os.lstat


def casefolding_lstat(path, *args, **kwargs):
    """``os.lstat`` as a folder that ignores letter case answers it.

    Any spelling of a name that exists in the folder resolves to that
    entry; a name with no entry in any spelling is not found.
    """
    path = os.fspath(path)
    folder, name = os.path.split(path)
    try:
        entries = os.listdir(folder or ".")
    except OSError:
        return _REAL_LSTAT(path, *args, **kwargs)
    for entry in entries:
        if entry.casefold() == name.casefold():
            return _REAL_LSTAT(os.path.join(folder, entry), *args, **kwargs)
    return _REAL_LSTAT(path, *args, **kwargs)


def ignore_case(value=True):
    """Stub the folder check (the seam ``jobs`` gives the tests)."""
    return mock.patch.object(jobs, "_folder_ignores_case", return_value=value)


def folder_state(folder):
    """The names and modification time of ``folder``: a write changes it."""
    folder = Path(folder)
    return sorted(os.listdir(folder)), os.stat(folder).st_mtime_ns


class FolderIgnoresCaseTests(_JobsTestCase):
    """``jobs._folder_ignores_case``: a read-only look at how names are found."""

    def test_a_case_sensitive_folder_says_no(self):
        write_frame_tiff(self.tmp / "Roll_exposure01.tiff")
        self.assertFalse(jobs._folder_ignores_case(self.tmp))

    def test_two_files_differing_only_in_case_say_no(self):
        # Both spellings exist, so the lookup finds each: they are two
        # different files, which only a case-sensitive folder can hold.
        write_frame_tiff(self.tmp / "roll.tiff")
        write_frame_tiff(self.tmp / "ROLL.tiff", tint=9)
        self.assertFalse(jobs._folder_ignores_case(self.tmp))

    def test_a_folder_that_folds_case_says_yes(self):
        write_frame_tiff(self.tmp / "Roll_exposure01.tiff")
        with mock.patch.object(jobs.os, "lstat", casefolding_lstat):
            self.assertTrue(jobs._folder_ignores_case(self.tmp))

    def test_names_without_letters_are_skipped(self):
        # "001.tiff" has a case-less stem but a lettered suffix; a name
        # with no ASCII letter at all cannot be probed and is skipped.
        write_frame_tiff(self.tmp / "Gig_001.tiff")
        (self.tmp / "0001").mkdir()
        with mock.patch.object(jobs.os, "lstat", casefolding_lstat):
            self.assertTrue(jobs._folder_ignores_case(self.tmp))

    def test_an_empty_or_missing_folder_says_no(self):
        # Nothing there can collide with a new name.
        self.assertFalse(jobs._folder_ignores_case(self.tmp))
        self.assertFalse(jobs._folder_ignores_case(self.tmp / "absent"))
        self.assertFalse((self.tmp / "absent").exists())

    def test_nothing_is_written_into_the_folder(self):
        write_frame_tiff(self.tmp / "Roll_exposure01.tiff")
        before = folder_state(self.tmp)
        jobs._folder_ignores_case(self.tmp)
        with mock.patch.object(jobs.os, "lstat", casefolding_lstat):
            jobs._folder_ignores_case(self.tmp)
        self.assertEqual(folder_state(self.tmp), before)


class CaseInsensitiveNamingTests(_JobsTestCase):
    """A folder that ignores case: a name differing only in case is taken."""

    def setUp(self):
        super().setUp()
        patcher = ignore_case(True)
        patcher.start()
        self.addCleanup(patcher.stop)

    # -- the issue's two acceptance boxes ---------------------------------

    def test_roll_beside_Roll_exposure01_takes_the_next_free_name(self):
        write_frame_tiff(self.tmp / "Roll_exposure01.tiff")
        self.assertEqual(jobs._first_free_exposure_index(self.tmp, "roll", 1), 2)

    def test_batch_gig_beside_Gig_001_continues_at_002(self):
        folder = self.tmp / "gig"
        write_frame_tiff(folder / "Gig_001.tiff")
        self.assertEqual(jobs._existing_batch_index(folder, "gig"), 1)
        counters = {}
        jobs.seed_batch_counter(counters, "gig", folder)
        self.assertEqual(reserve_batch_index(counters, "gig"), 2)

    # -- every product of a base, and every scan path ---------------------

    def test_any_product_of_a_differently_cased_base_counts(self):
        write_frame_tiff(self.tmp / "ROLL_EXPOSURE01_capture8.tiff")
        (self.tmp / "Roll_Exposure02.tiff.densilume.json").write_text("{}")
        self.assertTrue(jobs._base_taken(self.tmp, "roll_exposure01"))
        self.assertTrue(jobs._base_taken(self.tmp, "roll_exposure02"))
        self.assertFalse(jobs._base_taken(self.tmp, "roll_exposure03"))
        self.assertEqual(jobs._first_free_exposure_index(self.tmp, "roll", 1), 3)

    def test_the_stored_counter_moves_past_a_differently_cased_batch(self):
        folder = self.tmp / "gig"
        write_frame_tiff(folder / "GIG_004_capture8.tiff")

        class Store:
            def __init__(self):
                self.values = {"batch_counters": {"gig": 1}}

            def get(self, key):
                return self.values.get(key)

            def set(self, key, value):
                self.values[key] = value

        store = Store()
        jobs.seed_batch_counter(store, "gig", folder)
        self.assertEqual(store.values["batch_counters"], {"gig": 4})

    def test_start_scan_roll_beside_Roll_takes_002(self):
        write_frame_tiff(self.tmp / "Roll.tiff")
        scan, final = jobs.free_scan_paths(self.tmp / "roll.tiff", "8")
        self.assertEqual((Path(scan).name, Path(final).name), ("roll_002.tiff",) * 2)

        write_frame_tiff(self.tmp / "ROLL_002.tiff")
        scan, final = jobs.free_scan_paths(self.tmp / "roll.tiff", "16-gray")
        self.assertEqual(
            (Path(scan).name, Path(final).name),
            ("roll_003_capture8.tiff", "roll_003.tiff"),
        )

    def test_start_scan_after_the_dialog_still_writes_the_chosen_file(self):
        # The save dialog asked before replacing (#286): unchanged.
        write_frame_tiff(self.tmp / "Roll.tiff")
        scan, _final = jobs.free_scan_paths(
            self.tmp / "roll.tiff", "8", reuse_chosen=True
        )
        self.assertEqual(Path(scan).name, "roll.tiff")

    def test_scan_jobs_never_overwrite_a_differently_cased_scan(self):
        earlier = self.tmp / "Roll_exposure01.tiff"
        earlier.write_bytes(b"an earlier scan")
        batch_folder = self.tmp / "gig"
        batch_folder.mkdir()
        earlier_batch = batch_folder / "Gig_001.tiff"
        earlier_batch.write_bytes(b"an earlier batch scan")
        before = {p: p.read_bytes() for p in (earlier, earlier_batch)}

        plain = jobs.ScanJob(
            name="roll", exposures=[make_exposure()], output={"dir": str(self.tmp)}
        )
        batch = jobs.ScanJob(
            name="roll",
            exposures=[make_exposure()],
            output={"dir": str(batch_folder), "batch_name": "gig"},
        )
        results = jobs.run_jobs([plain, batch])

        self.assertEqual(
            [Path(path).name for result in results for path in result["files"]],
            ["roll_exposure02.tiff", "gig_002.tiff"],
        )
        for path, data in before.items():
            self.assertEqual(path.read_bytes(), data, path.name)


class CaseSensitiveNamingTests(_JobsTestCase):
    """A case-sensitive folder keeps today's names (the issue's Assumption 1)."""

    def check_todays_names(self):
        write_frame_tiff(self.tmp / "Roll_exposure01.tiff")
        write_frame_tiff(self.tmp / "Roll.tiff")
        folder = self.tmp / "gig"
        write_frame_tiff(folder / "Gig_001.tiff")

        self.assertEqual(jobs._first_free_exposure_index(self.tmp, "roll", 1), 1)
        self.assertFalse(jobs._base_taken(self.tmp, "roll_exposure01"))
        self.assertEqual(jobs._existing_batch_index(folder, "gig"), 0)
        counters = {}
        jobs.seed_batch_counter(counters, "gig", folder)
        self.assertEqual(reserve_batch_index(counters, "gig"), 1)
        scan, final = jobs.free_scan_paths(self.tmp / "roll.tiff", "8")
        self.assertEqual((Path(scan).name, Path(final).name), ("roll.tiff",) * 2)
        # Same spelling is still taken, of course.
        self.assertEqual(jobs._first_free_exposure_index(self.tmp, "Roll", 1), 2)
        self.assertEqual(jobs._existing_batch_index(folder, "Gig"), 1)

    def test_stubbed_case_sensitive_folder(self):
        with ignore_case(False):
            self.check_todays_names()

    def test_real_scratch_folder(self):
        # The scratch folder is case-sensitive (ext4/tmpfs): the real
        # check, unstubbed, keeps today's names.
        write_frame_tiff(self.tmp / "Probe.tiff")
        if (self.tmp / "probe.tiff").exists():
            self.skipTest("the scratch folder itself ignores letter case")
        (self.tmp / "Probe.tiff").unlink()
        self.check_todays_names()


if __name__ == "__main__":
    unittest.main()
