"""Issue #212 — converting a scan again keeps the earlier results.

Before the fix every conversion of ``MyScan.tiff`` wrote into the same
``MyScan_converted/<adapter>/`` folder under the same file names. A
second run silently overwrote the first run's files and, because no
*new* file names appeared, reported "tool exited successfully but
produced no output files": nothing reached Compare and the manifest
listed no outputs. Now each run gets a fresh folder (``<adapter>``,
then ``<adapter>-2``, …) from ``studio.adapters.new_output_dir``.

Covered here:

1. ``NewOutputDirTests`` — the helper itself (no GTK): naming, an
   existing folder or file is never reused, concurrent callers never
   share a folder.
2. ``ConvertTwiceAdapterTests`` — the real minilab adapter run twice
   through ``run_with_recovery`` (no GTK).
3. ``ConvertPageTwiceTests`` / ``QueuePageTwiceTests`` — the Convert
   and Queue panes convert the same scan twice (GUI; skipped without a
   display). Run 1's outputs are byte-identical afterwards, run 2
   reports its own outputs (Convert hands them to Compare) and run 2's
   manifest lists them.

The converter is the real ``MinilabAdapter`` pointed at a stub shell
script that copies a different fixture TIFF on each run, so no real
converter tool and no scanner is ever touched. Originals are
byte-compared afterwards.

Issue: https://github.com/NRC2021/densilume/issues/212

Run from the repo root:

    python3 -m unittest tests.test_convert_again -v
"""

import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from PIL import Image  # noqa: E402

_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None


def make_scratch_dir() -> Path:
    """A private throwaway directory for one test."""
    return Path(
        tempfile.mkdtemp(prefix="pn-convert-again-", dir=_SCRATCH_BASE)
    ).resolve()


class _StubMinilabFixture:
    """A scan, two distinct "positives" and a stub minilab CLI.

    The stub answers ``--version`` and, for ``develop IN OUT``, copies
    ``run<N>.tif`` to ``OUT`` where N counts the develop calls — so the
    first and second conversions write different bytes under the same
    file name (``minilab.tif``), exactly the overwrite case.
    """

    def make_fixture(self):
        self.tmp = make_scratch_dir()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.scans = self.tmp / "scans"
        self.scans.mkdir()
        self.scan = self.scans / "MyScan.tiff"
        Image.new("RGB", (16, 12), (200, 150, 100)).save(self.scan)
        self.scan_bytes = self.scan.read_bytes()
        Image.new("RGB", (16, 12), (10, 20, 30)).save(self.tmp / "run1.tif")
        Image.new("RGB", (16, 12), (90, 80, 70)).save(self.tmp / "run2.tif")
        self.run_bytes = {
            n: (self.tmp / f"run{n}.tif").read_bytes() for n in (1, 2)
        }
        self.assertNotEqual(self.run_bytes[1], self.run_bytes[2])
        counter = self.tmp / "develop-count"
        cli = self.tmp / "stub-minilab"
        cli.write_text(
            "\n".join(
                [
                    "#!/bin/sh",
                    'if [ "$1" = "--version" ]; then',
                    '  echo "minilab 9.9.9"',
                    "  exit 0",
                    "fi",
                    f'n=$(cat "{counter}" 2>/dev/null || echo 0)',
                    "n=$((n + 1))",
                    f'echo "$n" > "{counter}"',
                    f'cp "{self.tmp}/run$n.tif" "$3"',
                    "",
                ]
            )
        )
        cli.chmod(0o755)
        self.cli = cli
        self.converted = self.scans / "MyScan_converted"

    def make_adapter(self):
        from studio.adapters import MinilabAdapter

        return MinilabAdapter(cli_path=str(self.cli))

    def assert_two_runs_kept(self, run1_outputs, run2_outputs):
        """Run 1's file is untouched; run 2 reports and manifests its own."""
        run1_file = self.converted / "minilab" / "minilab.tif"
        run2_file = self.converted / "minilab-2" / "minilab.tif"
        self.assertEqual([str(run1_file)], list(run1_outputs))
        self.assertEqual(
            run1_file.read_bytes(),
            self.run_bytes[1],
            "the first conversion's output was overwritten",
        )
        self.assertEqual(
            [str(run2_file)],
            list(run2_outputs),
            "the second conversion reported no (or the wrong) outputs",
        )
        self.assertEqual(run2_file.read_bytes(), self.run_bytes[2])
        manifest = json.loads(
            (self.converted / "minilab-2" / "minilab_manifest.json").read_text()
        )
        self.assertEqual(manifest["outputs"], [str(run2_file)])
        self.assertEqual(sorted(manifest["output_hashes"]), ["minilab.tif"])
        first = json.loads(
            (self.converted / "minilab" / "minilab_manifest.json").read_text()
        )
        self.assertEqual(first["outputs"], [str(run1_file)])
        self.assertEqual(self.scan.read_bytes(), self.scan_bytes)


class NewOutputDirTests(unittest.TestCase):
    """``new_output_dir`` claims a fresh folder per run (#212)."""

    def setUp(self):
        self.tmp = make_scratch_dir()
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_first_run_gets_the_plain_name_then_numbered(self):
        from studio.adapters import new_output_dir

        parent = self.tmp / "MyScan_converted"
        first = new_output_dir(parent, "negpy")
        second = new_output_dir(str(parent), "negpy")
        third = new_output_dir(parent, "negpy")
        self.assertEqual(first, str(parent / "negpy"))
        self.assertEqual(second, str(parent / "negpy-2"))
        self.assertEqual(third, str(parent / "negpy-3"))
        for path in (first, second, third):
            self.assertTrue(Path(path).is_dir())
            self.assertEqual(list(Path(path).iterdir()), [])
        # Another adapter's runs are numbered on their own.
        self.assertEqual(
            new_output_dir(parent, "darktable"), str(parent / "darktable")
        )

    def test_existing_folder_or_file_is_never_reused(self):
        from studio.adapters import new_output_dir

        parent = self.tmp / "out"
        (parent / "minilab").mkdir(parents=True)  # empty, still taken
        (parent / "minilab-2").write_bytes(b"a file, not a folder")
        self.assertEqual(new_output_dir(parent, "minilab"), str(parent / "minilab-3"))
        self.assertEqual((parent / "minilab-2").read_bytes(), b"a file, not a folder")

    def test_concurrent_runs_never_share_a_folder(self):
        from studio.adapters import new_output_dir

        parent = self.tmp / "race"
        claimed = []
        barrier = threading.Barrier(8)

        def claim():
            barrier.wait()
            claimed.append(new_output_dir(parent, "negpy"))

        threads = [threading.Thread(target=claim) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(len(set(claimed)), 8)


class ConvertTwiceAdapterTests(_StubMinilabFixture, unittest.TestCase):
    """The adapter + recovery path, run twice on one scan (no GTK)."""

    def setUp(self):
        self.make_fixture()

    def test_second_run_keeps_the_first_and_reports_its_own(self):
        from studio.adapters import new_output_dir
        from studio.adapters.recovery import run_with_recovery

        adapter = self.make_adapter()
        options = {"max_retries": 0}
        results = []
        for _ in range(2):
            out_dir = new_output_dir(self.converted, adapter.name)
            results.append(
                run_with_recovery(adapter, str(self.scan), out_dir, options)
            )
        for result in results:
            self.assertEqual(result.exit_code, 0)
            self.assertNotIn(
                "tool exited successfully but produced no output files",
                result.warnings,
            )
        self.assert_two_runs_kept(results[0].outputs, results[1].outputs)


def _gtk_or_skip():
    try:
        import gi

        gi.require_version("Gtk", "4.0")
        gi.require_version("Adw", "1")
        from gi.repository import Gtk
    except Exception as exc:  # pragma: no cover - env dependent
        raise unittest.SkipTest(f"GTK/libadwaita unavailable: {exc}")
    if not Gtk.init_check():
        raise unittest.SkipTest("no display available for GUI wiring tests")
    try:
        Gtk.Window()  # canary: some setups pass init_check but fail here
    except RuntimeError as exc:
        raise unittest.SkipTest(f"display unusable: {exc}")


def wait_until(predicate, timeout=15.0):
    """Pump the main loop (non-blocking) until predicate() is true."""
    from gi.repository import GLib

    context = GLib.MainContext.default()
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() > deadline:
            return False
        if not context.iteration(False):
            time.sleep(0.001)
    return True


class ConvertPageTwiceTests(_StubMinilabFixture, unittest.TestCase):
    """The Convert pane converts the same scan twice (needs a display)."""

    @classmethod
    def setUpClass(cls):
        _gtk_or_skip()

    def setUp(self):
        self.make_fixture()
        adapter = self.make_adapter()
        import studio.ui.convert_page as convert_module
        import studio.ui.queue_page as queue_module

        for module in (convert_module, queue_module):
            patcher = mock.patch.object(
                module, "get_all_adapters", lambda: [adapter]
            )
            patcher.start()
            self.addCleanup(patcher.stop)

        from studio.settings import Settings
        from studio.ui.window import StudioWindow
        from tests.startup_support import stub_startup_probes, wait_for_startup

        settings = Settings(path=self.tmp / "settings.json")
        settings.set("library_dir", str(self.tmp))
        stub_startup_probes(self)
        self.window = StudioWindow(settings=settings)
        self.addCleanup(self.window.destroy)
        self.assertTrue(wait_for_startup(self.window), "startup never finished")
        self.convert = self.window._pages["convert"]
        self.compare = self.window._pages["compare"]

    def convert_once(self):
        self.convert.set_input_path(str(self.scan))
        self.assertEqual(self.convert._get_selected_adapters(), ["minilab"])
        self.convert._convert_button.emit("clicked")
        self.assertTrue(
            wait_until(lambda: not self.convert._converting),
            "the conversion never finished",
        )
        return dict(self.convert._results["minilab"])

    def test_converting_twice_keeps_run_one_and_hands_run_two_to_compare(self):
        first = self.convert_once()
        second = self.convert_once()
        self.assertEqual(first["status"], "pass")
        self.assertEqual(second["status"], "pass")
        self.assertNotIn(
            "tool exited successfully but produced no output files",
            second["warnings"],
        )
        self.assert_two_runs_kept(first["outputs"], second["outputs"])
        run2_file = str(self.converted / "minilab-2" / "minilab.tif")
        # Compare got run 2's output and auto-selected it.
        self.assertEqual(self.compare.get_selected_output(), run2_file)
        # The latest result row offers Open in Develop for the new TIFF.
        row = self.convert._result_rows[-1]
        self.assertIsNotNone(_find_button(row, "Open in Develop"))


class QueuePageTwiceTests(_StubMinilabFixture, unittest.TestCase):
    """The Queue pane converts the same scan twice (needs a display)."""

    @classmethod
    def setUpClass(cls):
        _gtk_or_skip()

    def setUp(self):
        self.make_fixture()
        adapter = self.make_adapter()
        import studio.ui.queue_page as queue_module
        import studio.ui.scan_page as scan_module
        from studio import startup
        from studio.settings import Settings

        for target, name, stub in (
            (queue_module, "get_all_adapters", lambda: [adapter]),
            (scan_module, "list_scanners", lambda timeout=30: []),
        ):
            patcher = mock.patch.object(target, name, stub)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.page = queue_module.QueuePage(
            settings=Settings(path=self.tmp / "settings.json")
        )
        self.page.apply_adapter_availability(
            startup.check_converter_availability(self.page.get_adapters())
        )

    def run_queue_once(self):
        self.page._run_button.emit("clicked")
        self.assertTrue(
            wait_until(lambda: not self.page._running),
            "the queue never finished",
        )
        return dict(self.page._queue[0]["result"]["minilab"])

    def test_queue_twice_keeps_run_one_and_reports_run_two(self):
        # The Queue ticks only NegPy and darktable by default.
        self.page._adapter_checks["minilab"].set_active(True)
        self.page._add_to_queue(str(self.scan))
        self.page._update_run_state()
        self.assertEqual(self.page._get_selected_adapters(), ["minilab"])
        first = self.run_queue_once()
        second = self.run_queue_once()
        self.assertEqual(first["status"], "pass")
        self.assertEqual(second["status"], "pass")
        self.assertNotIn(
            "tool exited successfully but produced no output files",
            second["warnings"],
        )
        self.assert_two_runs_kept(first["outputs"], second["outputs"])


def _find_button(widget, label):
    """Depth-first search for a Gtk.Button with this label."""
    from gi.repository import Gtk

    if isinstance(widget, Gtk.Button) and widget.get_label() == label:
        return widget
    child = widget.get_first_child()
    while child is not None:
        found = _find_button(child, label)
        if found is not None:
            return found
        child = child.get_next_sibling()
    return None


if __name__ == "__main__":
    unittest.main()
