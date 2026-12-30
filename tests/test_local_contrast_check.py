"""Issue #180: the Local contrast note says, before any preview, what will run.

CLAHE needs OpenCV in the filmscan venv; 16-bit saves do not. The app now
asks that question by itself (``venv_worker.OpenCvCheck``), once, with the
startup checks, and the note reads the answer without waiting for it.

Covers the issue's acceptance criteria: a venv without OpenCV gives the
fallback note before any preview; a probe that has not answered does not
hold up building the panel; ``venv_worker.available()`` still ignores
OpenCV. Also: the window hands the answer to the Edit pane's note, a
failed check counts as no OpenCV, and a live render's report wins over
the check.

The venv is a stub shell script everywhere, so no test needs (or touches)
the real one. The GUI tests need a display.

Issue: https://github.com/NRC2021/densilume/issues/180

Run from the repo root:

    python3 -m unittest tests.test_local_contrast_check -v
"""

import importlib.util
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from studio import startup, venv_worker  # noqa: E402
from studio.ops import adaptive_contrast  # noqa: E402

_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None

VENV_NOTE = adaptive_contrast.ENGINE_CLAHE_NOTE
FALLBACK_NOTE = adaptive_contrast.ENGINE_FALLBACK_NOTE
CHECKING_NOTE = "Checking how local contrast will run…"

#: A venv python that has everything except the modules in ``$missing``.
_STUB_PYTHON = """#!/bin/sh
echo "$2" >> "{log}"
while [ -e "{hold}" ]; do sleep 0.01; done
for module in {missing}; do
    case "$2" in *"$module"*) exit 1 ;; esac
done
exit 0
"""


def _gtk_available() -> bool:
    try:
        import gi

        gi.require_version("Gtk", "4.0")
        gi.require_version("Adw", "1")
        return True
    except Exception:
        return False


GTK_AVAILABLE = _gtk_available()


class _StubVenvTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(
            tempfile.mkdtemp(prefix="pn-opencv-check-", dir=_SCRATCH_BASE)
        ).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.log = self.tmp / "probes.log"
        self.hold = self.tmp / "hold"

    def make_venv_python(self, missing=()):
        """An executable stub that fails to import the ``missing`` modules."""
        python_path = self.tmp / "python"
        python_path.write_text(
            _STUB_PYTHON.format(log=self.log, hold=self.hold, missing=" ".join(missing))
        )
        python_path.chmod(0o755)
        return python_path

    def get_probes(self):
        return self.log.read_text().splitlines() if self.log.exists() else []


class OpenCvCheckTests(_StubVenvTestCase):
    """The probe itself: one run, one answer, never an exception."""

    def test_a_venv_with_opencv_can_run_clahe(self):
        check = venv_worker.OpenCvCheck(self.make_venv_python())
        self.assertIsNone(check.get_answer(), "nothing asked yet")
        self.assertIs(check.run(), True)
        self.assertIs(check.get_answer(), True)

    def test_a_venv_without_opencv_cannot(self):
        check = venv_worker.OpenCvCheck(self.make_venv_python(missing=["cv2"]))
        self.assertIs(check.run(), False)
        self.assertIs(check.get_answer(), False)

    def test_a_missing_or_broken_venv_cannot_and_never_raises(self):
        self.assertIs(venv_worker.OpenCvCheck(self.tmp / "nowhere").run(), False)
        not_runnable = self.tmp / "python"
        not_runnable.write_text("not a program")
        self.assertIs(venv_worker.OpenCvCheck(not_runnable).run(), False)

    def test_a_probe_that_hangs_counts_as_no(self):
        self.hold.touch()
        self.addCleanup(self.hold.unlink, missing_ok=True)
        with mock.patch.object(venv_worker, "PROBE_TIMEOUT", 0.1):
            self.assertIs(venv_worker.OpenCvCheck(self.make_venv_python()).run(), False)

    def test_the_probe_runs_once(self):
        check = venv_worker.OpenCvCheck(self.make_venv_python())
        threads = [threading.Thread(target=check.run) for _ in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(10)
        check.run()
        self.assertEqual(len(self.get_probes()), 1)

    def test_16_bit_saves_still_do_not_need_opencv(self):
        """``available()`` answers for 16/48-bit work, as before (#76)."""
        # A fresh copy of the module: it has not asked any venv yet.
        spec = importlib.util.spec_from_file_location("fresh_venv_worker", venv_worker.__file__)
        fresh_venv_worker = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(fresh_venv_worker)
        fresh_venv_worker.VENV_PYTHON = self.make_venv_python(missing=["cv2"])
        self.assertTrue(fresh_venv_worker.available())
        self.assertIs(fresh_venv_worker.opencv_check.run(), False)
        self.assertNotIn("cv2", self.get_probes()[0])
        self.assertIn("cv2", self.get_probes()[1])

    def test_the_overlay_lines(self):
        self.assertEqual(startup.LOCAL_CONTRAST_STARTED_TEXT, "Checking local contrast…")
        self.assertEqual(
            startup.describe_local_contrast_result(True),
            "Local contrast: CLAHE (filmscan venv)",
        )
        self.assertEqual(
            startup.describe_local_contrast_result(False),
            "Local contrast: PIL fallback — the filmscan venv cannot run CLAHE",
        )


class _DisplayTestCase(_StubVenvTestCase):
    @classmethod
    def setUpClass(cls):
        from gi.repository import Gtk

        if not Gtk.init_check():
            raise unittest.SkipTest("no display available for GUI wiring tests")
        try:
            Gtk.Window()  # canary: some setups pass init_check but fail here
        except RuntimeError as exc:
            raise unittest.SkipTest(f"display unusable: {exc}")

    def use_check(self, check):
        patcher = mock.patch.object(venv_worker, "opencv_check", check)
        patcher.start()
        self.addCleanup(patcher.stop)


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class NoteTests(_DisplayTestCase):
    """The note on the panel, before and after the answer."""

    def make_panel(self):
        from studio.ui.adjust_panel import AdjustmentPanel

        return AdjustmentPanel()

    def get_note(self, panel):
        return panel.tools["adaptive_contrast"].note_label.get_text()

    def test_no_opencv_shows_the_fallback_before_any_preview(self):
        check = venv_worker.OpenCvCheck(self.make_venv_python(missing=["cv2"]))
        check.run()
        self.use_check(check)
        self.assertEqual(self.get_note(self.make_panel()), FALLBACK_NOTE)

    def test_opencv_shows_clahe_before_any_preview(self):
        check = venv_worker.OpenCvCheck(self.make_venv_python())
        check.run()
        self.use_check(check)
        self.assertEqual(self.get_note(self.make_panel()), VENV_NOTE)

    def test_a_probe_still_running_does_not_hold_up_the_panel(self):
        self.hold.touch()
        self.addCleanup(self.hold.unlink, missing_ok=True)
        check = venv_worker.OpenCvCheck(self.make_venv_python())
        self.use_check(check)
        worker = threading.Thread(target=check.run, daemon=True)
        worker.start()
        deadline = time.monotonic() + 5
        while not self.get_probes() and time.monotonic() < deadline:
            time.sleep(0.005)
        self.assertEqual(len(self.get_probes()), 1, "the probe never started")

        panel = self.make_panel()
        self.assertTrue(worker.is_alive(), "building the panel waited for the probe")
        self.assertEqual(self.get_note(panel), CHECKING_NOTE)

        self.hold.unlink()
        worker.join(10)
        panel.apply_local_contrast_check(check.get_answer())
        self.assertEqual(self.get_note(panel), VENV_NOTE)

    def test_building_the_panel_never_starts_a_probe(self):
        self.use_check(venv_worker.OpenCvCheck(self.make_venv_python()))
        self.make_panel()
        self.assertEqual(self.get_probes(), [])

    def test_what_a_preview_really_ran_wins_over_the_check(self):
        self.use_check(venv_worker.OpenCvCheck(self.make_venv_python()))
        panel = self.make_panel()
        tool = panel.tools["adaptive_contrast"]
        tool.set_live_engines({})  # a preview without local contrast: no news
        panel.apply_local_contrast_check(False)
        self.assertEqual(self.get_note(panel), FALLBACK_NOTE)
        tool.set_live_engines({"adaptive_contrast": adaptive_contrast.ENGINE_FALLBACK})
        panel.apply_local_contrast_check(True)
        self.assertEqual(self.get_note(panel), FALLBACK_NOTE)

    def test_the_answer_is_not_an_edit(self):
        self.use_check(venv_worker.OpenCvCheck(self.make_venv_python()))
        panel = self.make_panel()
        changes = []
        panel.connect("changed", lambda *_args: changes.append(1))
        panel.apply_local_contrast_check(True)
        self.assertEqual(changes, [])


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class WindowTests(_DisplayTestCase):
    """The real window: the startup check's answer reaches the Edit pane."""

    def open_and_get_note(self, probe):
        """Start the app with a stubbed ``probe``; the Edit pane's note after."""
        import studio.denoise as denoise_module
        import studio.depth as depth_module
        import studio.ui.convert_page as convert_module
        import studio.ui.queue_page as queue_module
        import studio.ui.scan_page as scan_module
        from studio.settings import Settings
        from studio.ui.adjust_panel import AdjustmentPanel
        from studio.ui.window import StudioWindow
        from tests import gui_harness

        noise = {"available": False, "engine": "pil-median", "reason": "stubbed"}
        stubs = (
            (scan_module, "list_scanners", lambda *_args, **_kwargs: []),
            (depth_module, "available_depths", lambda *_args, **_kwargs: ("8",)),
            (convert_module, "get_all_adapters", list),
            (queue_module, "get_all_adapters", list),
            (denoise_module, "check", lambda: noise),
            (
                venv_worker,
                "opencv_check",
                SimpleNamespace(run=probe, get_answer=lambda: None),
            ),
        )
        patchers = [mock.patch.object(*stub) for stub in stubs]
        for patcher in patchers:
            patcher.start()
        try:
            window = StudioWindow(settings=Settings(path=self.tmp / "settings.json"))
            self.addCleanup(window.destroy)
            panel = gui_harness.find_instance(window, AdjustmentPanel)
            tool = panel.tools["adaptive_contrast"]
            self.assertEqual(tool.note_label.get_text(), CHECKING_NOTE)
            gui_harness.wait_until(lambda: not window.is_starting_up())
            self.assertFalse(window.is_starting_up())
            return tool.note_label.get_text()
        finally:
            for patcher in patchers:
                patcher.stop()

    def test_the_edit_pane_note_follows_the_check(self):
        self.assertEqual(self.open_and_get_note(lambda: True), VENV_NOTE)
        self.assertEqual(self.open_and_get_note(lambda: False), FALLBACK_NOTE)

    def test_a_failed_check_never_promises_clahe(self):
        def probe():
            raise OSError("stubbed failure")

        self.assertEqual(self.open_and_get_note(probe), FALLBACK_NOTE)


if __name__ == "__main__":
    unittest.main()
