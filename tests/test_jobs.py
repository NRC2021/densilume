"""Issue #103 (PAR-53): tests for the GTK-free scan-job core.

Layers (the scanner is ALWAYS stubbed — ``studio.acquire`` is patched
here; no test in this file may ever touch a real scanner):

1. ``ExposureRunTests`` — ``run_exposure``: the per-exposure contract
   record (``ok`` / ``files`` / ``adjusted`` / ``sidecar`` / ``error``),
   the NEW ``_adjusted.tiff`` beside a byte-identical capture
   (originals are sacred), and "never raises" on malformed input.

2. ``JobRunTests`` — ``run_jobs``: N exposures give N files, an honest
   stop after the first exposure gives 1, one failing exposure does
   not stop the rest, and multi-pass scans two passes and merges.
   ``UnpreparedFolderTests`` (issue #216) — a job whose output folder
   cannot be created, read or written fails its own exposures only,
   with or without a batch name, the scanner is never called for it,
   and the run goes on with the next job.
   ``NamingTests`` — output names NEVER overwrite (issue #103): two
   runs over the same jobs — batch or plain — write different files
   and leave the first run's byte-identical, and a run alongside an
   earlier session's leftovers does not collide with them.

3. ``ScanJobTests`` / ``JobQueueTests`` — the deep copy of the
   exposures, the fixed ``output`` shape, and ``add`` / ``remove`` /
   ``list`` / ``clear`` from two threads (plain thread joins, no
   sleep-loop flakiness).

4. ``ScannerLockTests`` / ``WorkerSessionLockTests`` —
   ``SCANNER_LOCK`` is really taken and is a SESSION lock: a second
   concurrent caller gets "The scanner is busy with another scan", and
   the lock spans the gaps BETWEEN exposures of a session
   (``run_jobs``' batch and the preview window's ``_exposure_worker``)
   — a turned-away session scans nothing and every item reports the
   busy error.

5. ``BracketNameTests`` — issue #215: noise reduction (multi-sampling)
   works when the folder or base name holds ``{`` or ``}``; the real
   ``acquire.scan_frames`` runs over the stubbed ``scan_frame``.

6. ``HonestMultiPassStopTests`` — issue #313: a Stop pressed during
   any pass of a multi-pass exposure lets every pass scan and the
   merge run, then lands before the next exposure (``run_exposure``,
   ``run_jobs`` and the preview window's ``_exposure_worker``); a Stop
   before the first pass still scans nothing, a failed pass still
   fails only its exposure, and noise reduction (multi-sampling) still
   finishes all its passes.

Issue: https://github.com/NRC2021/densilume/issues/103
Issue: https://github.com/NRC2021/densilume/issues/313

Run from the repo root:

    python3 -m unittest tests.test_jobs -v
"""

import hashlib
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import studio.acquire as acquire_module  # noqa: E402
import studio.depth as depth_module  # noqa: E402
import studio.hdr as hdr_module  # noqa: E402
from studio import jobs  # noqa: E402

_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None


def _gtk_available() -> bool:
    """The worker's module imports GTK; skip its tests when it cannot."""
    try:
        import studio.ui.preview_window  # noqa: F401

        return True
    except Exception:
        return False


GTK_AVAILABLE = _gtk_available()
if GTK_AVAILABLE:
    from studio.ui.preview_window import PreviewWindow  # noqa: E402


def make_scratch_dir() -> Path:
    """A private throwaway directory for one test."""
    return Path(
        tempfile.mkdtemp(prefix="jobs-core-tests-", dir=_SCRATCH_BASE)
    ).resolve()


def make_exposure(**values):
    """An exposure dict exactly as PreviewCanvas.make_exposure builds it."""
    exposure = {
        "px": (0.0, 0.0, 100.0, 100.0),
        "mm": (0.0, 0.0, 12.7, 12.7),
        "checked": True,
        "brightness": 0,
        "contrast": 0,
        "multipass": None,
        "multisample": None,
        "levels": (0, 1.0, 255),
        "profile": None,
        "sharpen": 0.0,
        "grain": 0,
        "heal": False,
        "heal_sensitivity": 50,
        "wb_gains": None,
    }
    exposure.update(values)
    return exposure


def write_frame_tiff(path, tint=0) -> Path:
    """A tiny real TIFF standing in for one scan.

    ``tint`` makes each stand-in scan's bytes distinguishable, so a
    byte-compare catches a file being overwritten by a later run.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (40, 30), (tint % 256, 120, 140)).save(path, format="TIFF")
    return path


def pump_until(predicate, timeout=5.0):
    """Pump the GLib main loop (non-blocking) until predicate() is true.

    The idle callbacks the worker queues need a pump to land; no
    display and no widgets are involved.
    """
    from gi.repository import GLib

    context = GLib.MainContext.default()
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() > deadline:
            return False
        if not context.iteration(False):
            time.sleep(0.001)
    return True


class BlockGate:
    """Two events: the scan stub says it started, the test lets it end."""

    def __init__(self):
        self.entered = threading.Event()
        self.release = threading.Event()


#: The real multi-pass driver, saved before any test patches it: it only
#: reaches the scanner through ``acquire.scan_frame``, which every test
#: here stubs.
REAL_SCAN_FRAMES = acquire_module.scan_frames


class _JobsTestCase(unittest.TestCase):
    """Shared stubs — house rule: no test may touch the real scanner."""

    def setUp(self):
        self.tmp = make_scratch_dir()
        self.scan_calls = []
        self.merge_calls = []
        self.convert_calls = []
        self.fail_on_call = None
        self.block = None
        for patcher in (
            mock.patch.object(acquire_module, "scan_frame", self.fake_scan_frame),
            mock.patch.object(acquire_module, "scan_frames", self.fake_scan_frames),
            mock.patch.object(hdr_module, "merge_passes", self.fake_merge_passes),
            mock.patch.object(depth_module, "convert_depth", self.fake_convert_depth),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.addCleanup(shutil.rmtree, self.tmp, True)

    # -- stubs ----------------------------------------------------------

    def fake_scan_frame(
        self,
        output_path,
        area_mm,
        brightness=0,
        device=None,
        resolution=400,
        source="Flatbed",
        film_type=None,
        timeout=600,
        *,
        contrast=0,
    ):
        self.scan_calls.append(
            {
                "path": str(output_path),
                "area_mm": tuple(area_mm),
                "brightness": brightness,
                "contrast": contrast,
            }
        )
        if self.block is not None:
            self.block.entered.set()
            if not self.block.release.wait(10.0):
                raise RuntimeError("the blocking stub was never released")
        if (
            self.fail_on_call is not None
            and len(self.scan_calls) == self.fail_on_call
        ):
            raise RuntimeError("scan exploded (stubbed)")
        write_frame_tiff(output_path, tint=len(self.scan_calls))
        self.scan_calls[-1]["md5"] = hashlib.md5(
            Path(output_path).read_bytes()
        ).hexdigest()
        return {"exit_code": 0, "output_path": str(output_path)}

    def fake_scan_frames(self, frames_mm, output_pattern, **kwargs):
        # Multi-sampling is exercised end to end by
        # tests.test_preview_window; here it must never fire (and
        # certainly never reach the real scanner).
        raise AssertionError("scan_frames is not expected in these tests")

    def fake_merge_passes(self, input_paths, output_path):
        self.merge_calls.append((list(input_paths), str(output_path)))
        shutil.copyfile(input_paths[0], output_path)
        return {
            "success": True,
            "error": None,
            "method": "stub",
            "report": {"rms_between_passes": 0.0},
        }

    def fake_convert_depth(self, input_path, output_path, depth_id):
        self.convert_calls.append((str(input_path), str(output_path), depth_id))
        shutil.copyfile(input_path, output_path)
        return {
            "success": True,
            "error": None,
            "depth": depth_id,
            "output_path": str(output_path),
        }


class ExposureRunTests(_JobsTestCase):
    """``run_exposure`` — the one-exposure contract (issue #103)."""

    def test_returns_the_contract_keys(self):
        result = jobs.run_exposure(
            make_exposure(), str(self.tmp), "cap", {"depth": "8"}
        )
        self.assertTrue(result["ok"], result["error"])
        for key in ("ok", "files", "adjusted", "sidecar", "error"):
            self.assertIn(key, result)
        self.assertEqual(result["files"], [str(self.tmp / "cap.tiff")])
        self.assertIsNone(result["adjusted"])
        self.assertIsNone(result["error"])

    def test_the_capture_is_never_modified_by_the_adjustments(self):
        result = jobs.run_exposure(
            make_exposure(levels=(10, 1.5, 250), grain=3),
            str(self.tmp),
            "cap",
            {"depth": "8"},
        )
        self.assertTrue(result["ok"], result["error"])
        capture = self.tmp / "cap.tiff"
        adjusted = Path(result["adjusted"])
        self.assertTrue(adjusted.is_file())
        self.assertEqual(adjusted.name, "cap_adjusted.tiff")
        # Originals are sacred: the capture is byte-identical to what
        # the scanner wrote (byte-compare, house rule).
        self.assertEqual(
            hashlib.md5(capture.read_bytes()).hexdigest(),
            self.scan_calls[0]["md5"],
        )
        self.assertIn("adjustments: levels, grain reduction", result["summary"])
        self.assertTrue(Path(result["sidecar"]).is_file())

    def test_run_exposure_never_raises(self):
        broken = jobs.run_exposure(
            {"mm": None}, str(self.tmp), "bad", {"depth": "8"}
        )
        self.assertFalse(broken["ok"])
        self.assertTrue(broken["error"])
        self.assertEqual(broken["files"], [])
        bad_settings = jobs.run_exposure(
            make_exposure(brightness="not-a-number"),
            str(self.tmp),
            "bad2",
            {"depth": "8"},
        )
        self.assertFalse(bad_settings["ok"])
        self.assertTrue(bad_settings["error"])
        self.assertEqual(bad_settings["files"], [])


class JobRunTests(_JobsTestCase):
    """``run_jobs`` — batches of exposures (issue #103)."""

    def make_job(self, count=3, **output):
        output.setdefault("dir", str(self.tmp))
        return jobs.ScanJob(
            name="roll",
            exposures=[make_exposure(brightness=n) for n in range(count)],
            output=output,
        )

    def test_n_exposures_give_n_files(self):
        progress = []
        results = jobs.run_jobs(
            [self.make_job(3)],
            progress=lambda done, total, result: progress.append((done, total)),
        )
        self.assertEqual(len(results), 3)
        files = [path for result in results for path in result["files"]]
        self.assertEqual(len(files), 3)
        for result in results:
            self.assertTrue(result["ok"], result["error"])
            self.assertEqual(len(result["files"]), 1)
            self.assertTrue(Path(result["files"][0]).is_file())
        self.assertEqual(
            [Path(path).name for path in files],
            ["roll_exposure01.tiff", "roll_exposure02.tiff", "roll_exposure03.tiff"],
        )
        self.assertEqual(progress, [(1, 3), (2, 3), (3, 3)])

    def test_a_stop_after_the_first_exposure_gives_one(self):
        results = jobs.run_jobs(
            [self.make_job(3)],
            stop_check=lambda: len(self.scan_calls) >= 1,
        )
        self.assertEqual(len(results), 1)
        self.assertEqual(len(results[0]["files"]), 1)
        self.assertEqual(len(self.scan_calls), 1)
        self.assertFalse((self.tmp / "roll_exposure02.tiff").exists())

    def test_one_failing_exposure_does_not_stop_the_rest(self):
        self.fail_on_call = 2
        results = jobs.run_jobs([self.make_job(3)])
        self.assertEqual([result["ok"] for result in results], [True, False, True])
        self.assertIn("scan exploded (stubbed)", results[1]["error"])
        self.assertEqual(
            [
                Path(result["files"][0]).name
                for result in results
                if result["ok"]
            ],
            ["roll_exposure01.tiff", "roll_exposure03.tiff"],
        )
        self.assertFalse((self.tmp / "roll_exposure02.tiff").exists())

    def test_multipass_scans_two_passes_and_merges(self):
        job = jobs.ScanJob(
            name="roll",
            exposures=[make_exposure(brightness=5, multipass=-40)],
            output={"dir": str(self.tmp)},
        )
        results = jobs.run_jobs([job])
        self.assertTrue(results[0]["ok"], results[0]["error"])
        self.assertTrue(results[0]["multipass"])
        self.assertEqual([call["brightness"] for call in self.scan_calls], [5, -35])
        stem = self.tmp / "roll_exposure01"
        self.assertEqual(
            self.merge_calls,
            [
                (
                    [f"{stem}_p1.tiff", f"{stem}_p2.tiff"],
                    f"{stem}.tiff",
                )
            ],
        )
        self.assertIn("multi-pass offset -40", results[0]["summary"])


class UnpreparedFolderTests(_JobsTestCase):
    """Issue #216: a job whose folder cannot be prepared fails alone.

    The folder is blocked by a plain FILE standing where its parent
    directory should be, so ``mkdir`` fails for every user (root
    included) without touching permissions.
    """

    def test_an_unwritable_batch_folder_fails_only_its_own_job(self):
        blocker = self.tmp / "unplugged"
        blocker.write_bytes(b"not a folder")
        bad_dir = blocker / "batch"
        job_list = [
            jobs.ScanJob(
                name="first",
                exposures=[make_exposure(), make_exposure()],
                output={"dir": str(self.tmp / "one")},
            ),
            jobs.ScanJob(
                name="second",
                exposures=[make_exposure(), make_exposure()],
                output={"dir": str(bad_dir), "batch_name": "roll"},
            ),
            jobs.ScanJob(
                name="third",
                exposures=[make_exposure(), make_exposure()],
                output={"dir": str(self.tmp / "three")},
            ),
        ]
        progress = []
        results = jobs.run_jobs(
            job_list,
            progress=lambda done, total, result: progress.append((done, total)),
        )

        self.assertEqual(
            [result["ok"] for result in results],
            [True, True, False, False, True, True],
        )
        for result in results[2:4]:
            self.assertIn("output folder not ready", result["error"])
            self.assertEqual(result["files"], [])
        self.assertEqual(
            [Path(result["files"][0]).name for result in results if result["ok"]],
            [
                "first_exposure01.tiff",
                "first_exposure02.tiff",
                "third_exposure01.tiff",
                "third_exposure02.tiff",
            ],
        )
        # Nothing was scanned for the job that could not be prepared.
        self.assertEqual(len(self.scan_calls), 4)
        self.assertFalse(any(str(blocker) in call["path"] for call in self.scan_calls))
        self.assertEqual(blocker.read_bytes(), b"not a folder")
        self.assertEqual(progress, [(n, 6) for n in range(1, 7)])

    def test_an_unreadable_plain_folder_fails_the_exposure_not_the_run(self):
        job_list = [
            jobs.ScanJob(
                name="first",
                exposures=[make_exposure()],
                output={"dir": str(self.tmp)},
            ),
            jobs.ScanJob(
                name="second",
                exposures=[make_exposure()],
                output={"dir": str(self.tmp)},
            ),
        ]
        real_first_free = jobs._first_free_exposure_index

        def first_free(out_dir, job_name, start):
            if job_name == "first":
                raise PermissionError(13, "Permission denied", out_dir)
            return real_first_free(out_dir, job_name, start)

        with mock.patch.object(jobs, "_first_free_exposure_index", first_free):
            results = jobs.run_jobs(job_list)

        self.assertEqual([result["ok"] for result in results], [False, True])
        self.assertIn("Permission denied", results[0]["error"])
        self.assertEqual(len(self.scan_calls), 1)


    def test_a_plain_job_whose_folder_cannot_be_created_is_never_scanned(self):
        """Issue #216: a job without a batch name is prepared too."""
        blocker = self.tmp / "unplugged"
        blocker.write_bytes(b"not a folder")
        job_list = [
            jobs.ScanJob(
                name="plain",
                exposures=[make_exposure(), make_exposure()],
                output={"dir": str(blocker / "plain")},
            ),
            jobs.ScanJob(
                name="next",
                exposures=[make_exposure()],
                output={"dir": str(self.tmp / "next")},
            ),
        ]
        results = jobs.run_jobs(job_list)

        self.assertEqual([result["ok"] for result in results], [False, False, True])
        for result in results[:2]:
            self.assertIn("output folder not ready", result["error"])
        self.assertEqual(
            [call["path"] for call in self.scan_calls],
            [str(self.tmp / "next" / "next_exposure01.tiff")],
        )
        self.assertEqual(blocker.read_bytes(), b"not a folder")

    @unittest.skipIf(
        hasattr(os, "geteuid") and os.geteuid() == 0,
        "root ignores folder permissions",
    )
    def test_a_read_only_existing_folder_is_never_scanned(self):
        """Issue #216: an existing read-only folder fails before the scan.

        ``mkdir(exist_ok=True)`` and listing the folder both succeed on
        it, so the write check is what keeps the scanner out — for a
        batch job and a plain job alike.
        """
        locked = self.tmp / "locked"
        locked.mkdir()
        (locked / "keep.txt").write_bytes(b"already here")
        locked.chmod(0o555)
        # Runs before setUp's rmtree (cleanups are last in, first out).
        self.addCleanup(locked.chmod, 0o755)
        job_list = [
            jobs.ScanJob(
                name="batch",
                exposures=[make_exposure()],
                output={"dir": str(locked), "batch_name": "roll"},
            ),
            jobs.ScanJob(
                name="plain",
                exposures=[make_exposure()],
                output={"dir": str(locked)},
            ),
        ]
        results = jobs.run_jobs(job_list)

        self.assertEqual([result["ok"] for result in results], [False, False])
        for result in results:
            self.assertIn("output folder not ready", result["error"])
            self.assertIn("Permission denied", result["error"])
        self.assertEqual(self.scan_calls, [])
        self.assertEqual(sorted(p.name for p in locked.iterdir()), ["keep.txt"])
        self.assertEqual((locked / "keep.txt").read_bytes(), b"already here")


class NamingTests(_JobsTestCase):
    """Output names never overwrite (issue #103, originals sacred).

    Two runs over the same jobs — or a run alongside leftovers of an
    earlier session — must never share a base name: the first run's
    files stay byte-identical.
    """

    def file_md5s(self, paths):
        return {
            path: hashlib.md5(Path(path).read_bytes()).hexdigest()
            for path in paths
        }

    def test_two_batch_runs_never_share_a_file(self):
        job = jobs.ScanJob(
            name="roll",
            exposures=[make_exposure(), make_exposure()],
            output={"dir": str(self.tmp), "batch_name": "Band-2026"},
        )
        first = jobs.run_jobs([job])
        first_files = [path for result in first for path in result["files"]]
        self.assertEqual(
            [Path(path).name for path in first_files],
            ["Band-2026_001.tiff", "Band-2026_002.tiff"],
        )
        before = self.file_md5s(first_files)

        second = jobs.run_jobs([job])
        second_files = [path for result in second for path in result["files"]]
        self.assertEqual(
            [Path(path).name for path in second_files],
            ["Band-2026_003.tiff", "Band-2026_004.tiff"],
        )
        self.assertTrue(set(first_files).isdisjoint(second_files))
        # The first run's outputs are byte-identical afterwards.
        self.assertEqual(self.file_md5s(first_files), before)

    def test_two_plain_runs_never_share_a_file(self):
        job = jobs.ScanJob(
            name="roll",
            exposures=[make_exposure(), make_exposure()],
            output={"dir": str(self.tmp)},
        )
        first = jobs.run_jobs([job])
        first_files = [path for result in first for path in result["files"]]
        self.assertEqual(
            [Path(path).name for path in first_files],
            ["roll_exposure01.tiff", "roll_exposure02.tiff"],
        )
        before = self.file_md5s(first_files)

        second = jobs.run_jobs([job])
        second_files = [path for result in second for path in result["files"]]
        self.assertEqual(
            [Path(path).name for path in second_files],
            ["roll_exposure03.tiff", "roll_exposure04.tiff"],
        )
        self.assertTrue(set(first_files).isdisjoint(second_files))
        # The first run's outputs are byte-identical afterwards.
        self.assertEqual(self.file_md5s(first_files), before)

    def test_leftovers_of_an_earlier_session_are_skipped(self):
        # Hand-written products of an earlier session: a multi-pass
        # file, a deep capture, a capture with its sidecar and an
        # adjusted product.
        leftovers = [
            self.tmp / "Band-2026_003_p1.tiff",
            self.tmp / "Band-2026_007_capture8.tiff",
            self.tmp / "roll_exposure01.tiff",
            self.tmp / "roll_exposure01.tiff.densilume.json",
            self.tmp / "roll_exposure02_adjusted.tiff",
        ]
        for number, path in enumerate(leftovers, start=1):
            write_frame_tiff(path, tint=number)
        before = self.file_md5s(leftovers)

        batch = jobs.ScanJob(
            name="roll",
            exposures=[make_exposure()],
            output={"dir": str(self.tmp), "batch_name": "Band-2026"},
        )
        plain = jobs.ScanJob(
            name="roll",
            exposures=[make_exposure(), make_exposure()],
            output={"dir": str(self.tmp)},
        )
        batch_files = [
            path for result in jobs.run_jobs([batch]) for path in result["files"]
        ]
        plain_files = [
            path for result in jobs.run_jobs([plain]) for path in result["files"]
        ]

        # The batch continues after 007; the plain path skips 01 (its
        # capture + sidecar) and 02 (its adjusted product).
        self.assertEqual(
            [Path(path).name for path in batch_files], ["Band-2026_008.tiff"]
        )
        self.assertEqual(
            [Path(path).name for path in plain_files],
            ["roll_exposure03.tiff", "roll_exposure04.tiff"],
        )
        # The earlier session's files are byte-identical afterwards.
        self.assertEqual(self.file_md5s(leftovers), before)


class BracketNameTests(_JobsTestCase):
    """Issue #215: curly brackets in the folder or name, noise reduction on."""

    def run_multisample(self, out_dir, base):
        out_dir.mkdir(parents=True, exist_ok=True)
        with mock.patch.object(acquire_module, "scan_frames", REAL_SCAN_FRAMES):
            return jobs.run_exposure(
                make_exposure(multisample=2), str(out_dir), base, {"depth": "8"}
            )

    def test_brackets_in_folder_and_name_scan_and_keep_their_names(self):
        out_dir = self.tmp / "Roll {2026}"
        result = self.run_multisample(out_dir, "scan {A}")

        self.assertTrue(result["ok"], result["error"])
        self.assertEqual(
            [call["path"] for call in self.scan_calls],
            [str(out_dir / "scan {A}_p1.tiff"), str(out_dir / "scan {A}_p2.tiff")],
        )
        self.assertTrue((out_dir / "scan {A}.tiff").is_file())

    def test_single_brace_names_work_too(self):
        for base in ("open {", "close }", "{0}", "{index}"):
            with self.subTest(base=base):
                self.scan_calls.clear()
                result = self.run_multisample(self.tmp / "plain", base)
                self.assertTrue(result["ok"], result["error"])
                self.assertEqual(
                    self.scan_calls[0]["path"],
                    str(self.tmp / "plain" / f"{base}_p1.tiff"),
                )

    def test_plain_names_are_unchanged(self):
        pattern = jobs.single_frame_output_pattern(self.tmp, "Gig-2026_003")
        self.assertEqual(
            pattern, str(self.tmp) + os.sep + "{index!s:.0s}Gig-2026_003.tiff"
        )
        result = self.run_multisample(self.tmp / "out", "cap")
        self.assertTrue(result["ok"], result["error"])
        self.assertEqual(
            [Path(call["path"]).name for call in self.scan_calls],
            ["cap_p1.tiff", "cap_p2.tiff"],
        )


class ScanJobTests(_JobsTestCase):
    """``ScanJob`` — the deep copy and the fixed output shape (#103)."""

    def test_exposures_are_deep_copied(self):
        source = [{"mm": (0.0, 0.0, 10.0, 10.0)}]
        job = jobs.ScanJob(
            name="roll", exposures=source, output={"dir": str(self.tmp)}
        )
        source[0]["mm"] = (9.0, 9.0, 9.0, 9.0)
        source.append({"mm": None})
        self.assertEqual(job.exposures, [{"mm": (0.0, 0.0, 10.0, 10.0)}])

    def test_output_always_carries_every_key(self):
        job = jobs.ScanJob(
            name="roll",
            exposures=[],
            output={"dir": str(self.tmp), "depth": "16-gray"},
        )
        self.assertEqual(
            sorted(job.output),
            [
                "batch_name", "depth", "dir", "film_type", "resolution", "source",
                "working_space",
            ],
        )
        self.assertEqual(job.output["working_space"], "srgb")
        self.assertEqual(job.output["depth"], "16-gray")
        self.assertEqual(job.output["batch_name"], "")
        self.assertEqual(job.output["resolution"], 400)

    def test_bad_input_raises_value_error(self):
        with self.assertRaises(ValueError):
            jobs.ScanJob(name="", exposures=[])
        with self.assertRaises(ValueError):
            jobs.ScanJob(name="roll", exposures=[1])
        with self.assertRaises(ValueError):
            jobs.ScanJob(name="roll", exposures=[], output="nope")


class JobQueueTests(_JobsTestCase):
    """``JobQueue`` — add/remove/list/clear from two threads (#103)."""

    def test_add_remove_list_clear_from_two_threads(self):
        queue = jobs.JobQueue()
        produced = []
        removals = []

        def produce(offset):
            mine = []
            for number in range(50):
                job = jobs.ScanJob(
                    name=f"job-{offset}-{number}",
                    exposures=[],
                    output={"dir": str(self.tmp)},
                )
                queue.add(job)
                mine.append(job)
            for job in mine[:20]:
                removals.append(queue.remove(job))
            produced.extend(mine[20:])
            queue.list()

        threads = [
            threading.Thread(target=produce, args=(offset,)) for offset in (0, 1)
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(10.0)
        self.assertTrue(all(not thread.is_alive() for thread in threads))
        self.assertEqual(removals, [True] * 40)
        self.assertEqual(len(produced), 60)
        self.assertEqual(len(queue.list()), 60)

        def drain():
            queue.clear()
            queue.list()

        threads = [threading.Thread(target=drain) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(10.0)
        self.assertTrue(all(not thread.is_alive() for thread in threads))
        self.assertEqual(queue.list(), [])


class ScannerLockTests(_JobsTestCase):
    """``SCANNER_LOCK`` — one scanner user at a time (issue #103)."""

    def test_a_held_lock_reports_the_busy_error(self):
        self.assertTrue(jobs.SCANNER_LOCK.acquire(blocking=False))
        try:
            result = jobs.run_exposure(
                make_exposure(), str(self.tmp), "cap", {"depth": "8"}
            )
        finally:
            jobs.SCANNER_LOCK.release()
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "The scanner is busy with another scan")
        self.assertEqual(result["files"], [])

    def test_a_second_concurrent_caller_gets_the_busy_error(self):
        gate = BlockGate()
        self.block = gate
        first = {}

        def worker():
            first["result"] = jobs.run_exposure(
                make_exposure(), str(self.tmp), "first", {"depth": "8"}
            )

        thread = threading.Thread(target=worker)
        thread.start()
        self.assertTrue(gate.entered.wait(10.0), "the first scan never started")

        second = jobs.run_exposure(
            make_exposure(), str(self.tmp), "second", {"depth": "8"}
        )
        self.assertFalse(second["ok"])
        self.assertEqual(second["error"], "The scanner is busy with another scan")
        batch = jobs.run_jobs(
            [
                jobs.ScanJob(
                    name="batch",
                    exposures=[make_exposure()],
                    output={"dir": str(self.tmp)},
                )
            ]
        )
        self.assertEqual(len(batch), 1)
        self.assertEqual(batch[0]["error"], "The scanner is busy with another scan")

        gate.release.set()
        thread.join(10.0)
        self.assertFalse(thread.is_alive())
        self.assertTrue(first["result"]["ok"], first["result"]["error"])
        self.assertTrue((self.tmp / "first.tiff").is_file())
        self.assertFalse((self.tmp / "second.tiff").exists())

    def test_run_jobs_holds_the_lock_between_exposures(self):
        """A batch lock spans the GAPS between exposures (issue #103)."""
        pause = threading.Event()
        resumed = threading.Event()
        batch = {}

        def progress(done, total, result):
            if done == 1:
                pause.set()
                resumed.wait(10.0)

        def session():
            batch["results"] = jobs.run_jobs(
                [
                    jobs.ScanJob(
                        name="roll",
                        exposures=[make_exposure() for _ in range(3)],
                        output={"dir": str(self.tmp)},
                    )
                ],
                progress=progress,
            )

        thread = threading.Thread(target=session)
        thread.start()
        self.assertTrue(pause.wait(10.0), "the batch never reached exposure 2")

        # Exposure 1 is done and exposure 2 has not started — the
        # scanner is STILL the batch's.
        self.assertTrue(jobs.SCANNER_LOCK.locked())
        intruder = jobs.run_exposure(
            make_exposure(), str(self.tmp), "intruder", {"depth": "8"}
        )
        self.assertFalse(intruder["ok"])
        self.assertEqual(intruder["error"], jobs.SCANNER_BUSY_ERROR)
        self.assertEqual(intruder["files"], [])

        resumed.set()
        thread.join(10.0)
        self.assertFalse(thread.is_alive())
        self.assertEqual(len(self.scan_calls), 3)  # the intruder scanned nothing
        self.assertEqual(len(batch["results"]), 3)
        self.assertTrue(all(result["ok"] for result in batch["results"]))
        self.assertFalse(jobs.SCANNER_LOCK.locked())


class FakeWorker:
    """Just enough of PreviewWindow for ``_exposure_worker`` (issue #103).

    The worker touches only these attributes, so its session logic is
    testable headless — no widgets, no display, no scanner.
    """

    def __init__(self):
        self._stop_requested = False
        self.statuses = []
        self.sessions = []
        self._batch_index = 0

    def set_status(self, text):
        self.statuses.append(text)

    def _seed_batch_counter(self, batch, out_dir):
        """The worker seeds the counter from the folder first (#193)."""

    def _reserve_batch_index(self, batch):
        self._batch_index += 1
        return self._batch_index

    def _exposure_session_done(self, outputs, errors, info):
        self.sessions.append((outputs, errors, info))


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class WorkerSessionLockTests(_JobsTestCase):
    """``_exposure_worker`` holds SCANNER_LOCK for its whole loop (#103).

    The lock is a SESSION lock: it spans the gaps between exposures, so
    a concurrent one-shot scan is turned away between frames — not only
    while a frame is being scanned. Driven deterministically: the
    worker pauses in the inter-exposure gap on a gate, the test probes
    the scanner from the main thread, then opens the gate.
    """

    def run_worker(self, window, count=3, batch_name="Lock2026"):
        """Start ``_exposure_worker`` on ``window`` in a thread."""
        selected = [(n, make_exposure(brightness=n)) for n in range(count)]
        thread = threading.Thread(
            target=PreviewWindow._exposure_worker,
            args=(
                window,
                selected,
                str(self.tmp),
                "roll",
                "8",
                400,
                "Flatbed",
                None,
                (200.0, 300.0),
                batch_name,
            ),
            daemon=True,
        )
        thread.start()
        return thread

    def test_the_lock_spans_the_gap_between_exposures(self):
        window = FakeWorker()
        pause = threading.Event()
        resumed = threading.Event()
        reserves = {"count": 0}

        def reserve(batch):
            reserves["count"] += 1
            if reserves["count"] == 2:
                # Exactly the gap between exposure 1 and exposure 2.
                pause.set()
                resumed.wait(10.0)
            return reserves["count"]

        window._reserve_batch_index = reserve
        thread = self.run_worker(window)
        self.assertTrue(
            pause.wait(10.0), "the session never reached exposure 2"
        )

        # The session holds the scanner BETWEEN exposures — a one-shot
        # caller must NOT get in here.
        self.assertTrue(jobs.SCANNER_LOCK.locked())
        intruder = jobs.run_exposure(
            make_exposure(), str(self.tmp), "intruder", {"depth": "8"}
        )
        self.assertFalse(intruder["ok"])
        self.assertEqual(intruder["error"], jobs.SCANNER_BUSY_ERROR)

        resumed.set()
        thread.join(10.0)
        self.assertFalse(thread.is_alive())
        self.assertEqual(len(self.scan_calls), 3)  # the intruder scanned nothing
        self.assertFalse(jobs.SCANNER_LOCK.locked())

    def test_a_turned_away_session_scans_nothing_and_reports_every_item(self):
        self.assertTrue(jobs.SCANNER_LOCK.acquire(blocking=False))
        window = FakeWorker()
        try:
            thread = self.run_worker(window, count=3, batch_name="")
            thread.join(10.0)  # the session runs while the lock is held
        finally:
            jobs.SCANNER_LOCK.release()
        self.assertFalse(thread.is_alive())

        # Nothing was scanned, and every item got the busy error.
        self.assertEqual(self.scan_calls, [])
        self.assertTrue(pump_until(lambda: window.sessions, timeout=5.0))
        outputs, errors, info = window.sessions[0]
        self.assertEqual(outputs, [])
        self.assertEqual(
            errors,
            [(nn, jobs.SCANNER_BUSY_ERROR) for nn in (1, 2, 3)],
        )
        self.assertEqual(info["captures"], [])
        self.assertFalse(info["stopped"])


class HonestMultiPassStopTests(_JobsTestCase):
    """Issue #313: Stop lets a multi-pass exposure finish all its passes.

    "Honest stop": the exposure already running always finishes. A Stop
    pressed during any pass of a multi-pass exposure lets every pass
    scan and the merge run; the Stop lands before the NEXT exposure.
    ``stop_on_call`` presses Stop while that scan call is in progress.
    """

    def setUp(self):
        super().setUp()
        self.stop_on_call = None
        self.stop_pressed = False
        self.on_stop = None

    def fake_scan_frame(self, output_path, area_mm, *args, **kwargs):
        if (
            self.stop_on_call is not None
            and len(self.scan_calls) + 1 == self.stop_on_call
        ):
            self.stop_pressed = True  # the user pressed Stop mid-scan
            if self.on_stop is not None:
                self.on_stop()
        return super().fake_scan_frame(output_path, area_mm, *args, **kwargs)

    def stop_check(self):
        return self.stop_pressed

    def multipass_job(self, count=2):
        return jobs.ScanJob(
            name="roll",
            exposures=[
                make_exposure(brightness=n, multipass=40) for n in range(count)
            ],
            output={"dir": str(self.tmp)},
        )

    def assert_merged(self, stem):
        stem = self.tmp / stem
        self.assertIn(
            ([f"{stem}_p1.tiff", f"{stem}_p2.tiff"], f"{stem}.tiff"),
            self.merge_calls,
        )
        self.assertTrue(Path(f"{stem}_p2.tiff").is_file())
        self.assertTrue(Path(f"{stem}.tiff").is_file())

    def test_a_stop_during_pass_one_still_scans_pass_two_and_merges(self):
        self.stop_on_call = 1
        result = jobs.run_exposure(
            make_exposure(brightness=5, multipass=-40),
            str(self.tmp),
            "cap",
            {"depth": "8"},
            stop_check=self.stop_check,
        )
        self.assertTrue(result["ok"], result["error"])
        self.assertFalse(result["stopped"])
        self.assertTrue(result["multipass"])
        self.assertEqual([call["brightness"] for call in self.scan_calls], [5, -35])
        self.assertEqual(result["files"], [str(self.tmp / "cap.tiff")])
        self.assert_merged("cap")

    def test_a_stop_during_pass_one_ends_the_run_before_the_next_exposure(self):
        self.stop_on_call = 1
        results = jobs.run_jobs([self.multipass_job(2)], stop_check=self.stop_check)
        self.assertEqual(len(results), 1)
        self.assertTrue(results[0]["ok"], results[0]["error"])
        self.assertFalse(results[0]["stopped"])
        self.assertEqual(len(self.scan_calls), 2)
        self.assert_merged("roll_exposure01")
        self.assertEqual(list(self.tmp.glob("roll_exposure02*")), [])

    def test_a_stop_during_the_last_pass_ends_the_run_before_the_next_exposure(self):
        self.stop_on_call = 2
        results = jobs.run_jobs([self.multipass_job(2)], stop_check=self.stop_check)
        self.assertEqual(len(results), 1)
        self.assertTrue(results[0]["ok"], results[0]["error"])
        self.assertEqual(len(self.scan_calls), 2)
        self.assert_merged("roll_exposure01")
        self.assertEqual(list(self.tmp.glob("roll_exposure02*")), [])

    def test_a_stop_before_the_first_pass_scans_nothing(self):
        self.stop_pressed = True
        result = jobs.run_exposure(
            make_exposure(multipass=40),
            str(self.tmp),
            "cap",
            {"depth": "8"},
            stop_check=self.stop_check,
        )
        self.assertFalse(result["ok"])
        self.assertTrue(result["stopped"])
        self.assertIsNone(result["error"])
        self.assertEqual(self.scan_calls, [])
        self.assertEqual(self.merge_calls, [])

    def test_a_failed_pass_fails_only_that_exposure(self):
        self.fail_on_call = 1  # pass 1 of exposure 1
        results = jobs.run_jobs([self.multipass_job(2)], stop_check=self.stop_check)
        self.assertEqual([result["ok"] for result in results], [False, True])
        self.assertIn("scan exploded (stubbed)", results[0]["error"])
        self.assertFalse((self.tmp / "roll_exposure01.tiff").exists())
        self.assert_merged("roll_exposure02")

    def test_noise_reduction_finishes_all_its_passes_after_a_stop(self):
        """Multi-sampling (issue #106) already finished honestly; pinned."""
        self.stop_on_call = 1
        with mock.patch.object(acquire_module, "scan_frames", REAL_SCAN_FRAMES):
            result = jobs.run_exposure(
                make_exposure(multisample=3),
                str(self.tmp),
                "cap",
                {"depth": "8"},
                stop_check=self.stop_check,
            )
        self.assertTrue(result["ok"], result["error"])
        self.assertFalse(result["stopped"])
        self.assertEqual(
            [Path(call["path"]).name for call in self.scan_calls],
            ["cap_p1.tiff", "cap_p2.tiff", "cap_p3.tiff"],
        )
        self.assertTrue((self.tmp / "cap.tiff").is_file())

    @unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
    def test_scan_selected_exposures_lets_a_multi_pass_exposure_finish(self):
        """The preview window's session shares the per-exposure body."""
        window = FakeWorker()
        self.on_stop = lambda: setattr(window, "_stop_requested", True)
        self.stop_on_call = 1  # pass 1 of exposure 1
        selected = [(n, make_exposure(brightness=n, multipass=40)) for n in range(2)]
        thread = threading.Thread(
            target=PreviewWindow._exposure_worker,
            args=(
                window, selected, str(self.tmp), "roll", "8", 400,
                "Flatbed", None, (200.0, 300.0), "",
            ),
            daemon=True,
        )
        thread.start()
        thread.join(10.0)
        self.assertFalse(thread.is_alive())
        self.assertTrue(pump_until(lambda: window.sessions, timeout=5.0))
        outputs, errors, info = window.sessions[0]
        self.assertEqual(errors, [])
        self.assertTrue(info["stopped"])  # it stopped before exposure 2
        self.assertTrue(info["multipass_used"])
        self.assertEqual(outputs, [str(self.tmp / "roll_exposure01.tiff")])
        self.assertEqual(len(self.scan_calls), 2)
        self.assert_merged("roll_exposure01")
        self.assertEqual(list(self.tmp.glob("roll_exposure02*")), [])


if __name__ == "__main__":
    unittest.main()
