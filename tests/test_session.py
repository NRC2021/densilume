"""The app session the workspaces share (issue #257).

``studio/session.py`` keeps what the panes pass to each other (the last
original, the conversion's input and results, the chosen positive, the
scan-job queue, the scanner's light, the startup answers, the running
jobs) in one GTK-free object. The main window's routes write it, and
its listeners feed the panes as the routes used to.

- ``SessionTests`` (no display, no GTK): listeners run in order after
  each write; a listener that raises is logged and the others still run
  (Luz, 2027-01-01); an unknown key raises ``ValueError`` (Luz); a write
  from another thread raises ``RuntimeError`` (Luz); running jobs keep
  their order and drop out when they end; the scanner's light needs
  words; the module imports no GTK.
- ``WindowRouteNamesTests`` (needs PyGObject, no display): every window
  method the panes call through ``get_ancestor(Gtk.Window)`` /
  ``get_transient_for()`` and ``hasattr`` still exists on the window
  (Risk 2 of the #257 plan: renaming one would break a route silently).
- ``WindowWritesSessionTests`` (GUI): the window's routes write the
  session, and the session feeds Convert, Compare and Export.

GUI tests skip without a display; no window is ever presented, probes
and adapters are stubbed and ``HOME`` is a scratch folder.

Issue: https://github.com/NRC2021/densilume/issues/257

Run from the repo root:

    GTK_A11Y=none python3 -m unittest tests.test_session -v
"""

import ast
import re
import sys
import threading
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from studio import session as session_module  # noqa: E402
from studio.session import AppSession  # noqa: E402
from tests import gui_harness as harness  # noqa: E402
from tests import window_support  # noqa: E402

STUDIO_UI = REPO_ROOT / "studio" / "ui"


class SessionTests(unittest.TestCase):
    """The session on its own: no display, no GTK."""

    def setUp(self):
        self.session = AppSession(scan_jobs=["the queue"])

    def test_every_key_starts_empty_and_scan_jobs_is_the_queue_given(self):
        self.assertEqual(
            session_module.KEYS,
            (
                "original", "convert_input", "convert_results", "selected_positive",
                "scan_jobs", "scanner", "capabilities", "activities", "selection",
            ),
        )
        self.assertIsNone(self.session.original)
        self.assertEqual(self.session.scan_jobs, ["the queue"])
        self.assertEqual(self.session.scanner, session_module.SCANNER_CHECKING)
        self.assertEqual(self.session.activities, ())
        self.assertEqual(self.session.selection, ())
        self.assertEqual(self.session.capabilities, {})

    def test_listeners_run_in_order_after_the_value_is_stored(self):
        calls = []
        self.session.listen("original", lambda value: calls.append(("a", value, self.session.original)))
        self.session.listen("original", lambda value: calls.append(("b", value, self.session.original)))
        self.session.listen("convert_input", lambda value: calls.append(("other", value)))
        self.session.set("original", "/scans/roll.tif")
        self.assertEqual(
            calls,
            [("a", "/scans/roll.tif", "/scans/roll.tif"), ("b", "/scans/roll.tif", "/scans/roll.tif")],
        )
        self.assertEqual(self.session.get("original"), "/scans/roll.tif")

    def test_a_listener_that_raises_is_logged_and_the_others_still_run(self):
        heard = []

        def broken(_value):
            raise RuntimeError("listener broke (stubbed)")

        self.session.listen("original", broken)
        self.session.listen("original", heard.append)
        with self.assertLogs("studio.session", level="ERROR") as logged:
            self.session.set("original", "/scans/a.tif")
        self.assertEqual(heard, ["/scans/a.tif"])
        self.assertEqual(self.session.original, "/scans/a.tif")
        self.assertIn("'original'", logged.output[0])
        self.assertIn("listener broke (stubbed)", "\n".join(logged.output))

    def test_an_unknown_key_raises_value_error(self):
        for call in (
            lambda: self.session.get("orignal"),
            lambda: self.session.set("orignal", 1),
            lambda: self.session.listen("orignal", print),
            lambda: self.session.unlisten("orignal", print),
        ):
            with self.assertRaises(ValueError):
                call()
        with self.assertRaises(AttributeError):
            self.session.orignal = "/scans/a.tif"  # no silent new attribute either

    def test_a_write_from_another_thread_raises_and_stores_nothing(self):
        errors = []

        def write():
            try:
                self.session.set("original", "/scans/elsewhere.tif")
            except RuntimeError as error:
                errors.append(error)

        worker = threading.Thread(target=write)
        worker.start()
        worker.join(5)
        self.assertEqual(len(errors), 1)
        self.assertIn("GLib.idle_add", str(errors[0]))
        self.assertIsNone(self.session.original)

    def test_running_jobs_keep_their_order_and_drop_out_when_they_end(self):
        heard = []
        self.session.listen("activities", heard.append)
        work, scanner = session_module.KIND_WORK, session_module.KIND_SCANNER
        self.session.report_activity("convert", work, "0 of 5 converters finished…", True)
        self.session.report_activity("scan", scanner, "Scanning…", True)
        self.session.report_activity("convert", work, "2 of 5 converters finished…", True)
        self.assertEqual(
            [(a.key, a.text) for a in self.session.activities],
            [("convert", "2 of 5 converters finished…"), ("scan", "Scanning…")],
        )
        self.assertTrue(self.session.is_scanner_busy())
        self.session.report_activity("scan", scanner, "", False)
        self.assertFalse(self.session.is_scanner_busy())
        count = len(heard)
        self.session.report_activity("never-started", work, "", False)
        self.assertEqual(len(heard), count, "ending a run that never started notified")
        with self.assertRaises(ValueError):
            self.session.report_activity("x", "nonsense", "text", True)

    def test_the_scanner_light_needs_a_known_state_and_words(self):
        self.session.set_scanner("ok", "Epson Perfection V550 — Ready", "epkowa:usb")
        self.assertEqual(
            self.session.scanner,
            session_module.ScannerState("ok", "Epson Perfection V550 — Ready", "epkowa:usb"),
        )
        with self.assertRaises(ValueError):
            self.session.set_scanner("green", "Ready")
        with self.assertRaises(ValueError):
            self.session.set_scanner("ok", "  ")

    def test_capabilities_are_stored_one_answer_at_a_time(self):
        first = self.session.capabilities
        self.session.set_capability("local_contrast", True)
        self.session.set_capability("converters", {"negpy": True})
        self.assertEqual(
            self.session.capabilities, {"local_contrast": True, "converters": {"negpy": True}}
        )
        self.assertEqual(first, {}, "the earlier value was changed in place")

    def test_the_session_imports_no_gtk(self):
        tree = ast.parse((REPO_ROOT / "studio" / "session.py").read_text())
        modules = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                modules.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                modules.add((node.module or "").split(".")[0] if node.level == 0 else "studio")
        self.assertEqual(modules - set(sys.stdlib_module_names), set())


def route_names_the_panes_call():
    """Window methods the panes reach through a window and ``hasattr``."""
    pattern = re.compile(r"hasattr\((?:root|window|self\._main_window), \"(\w+)\"\)")
    names = set()
    for path in sorted(STUDIO_UI.glob("*.py")):
        if path.name == "window.py":
            continue
        names.update(pattern.findall(path.read_text()))
    return names


class WindowRouteNamesTests(unittest.TestCase):
    """Risk 2: every route name a pane calls still exists on the window."""

    def test_the_grep_finds_the_known_routes(self):
        names = route_names_the_panes_call()
        for name in ("on_scan_complete", "on_convert_complete", "open_in_edit", "add_scan_job"):
            self.assertIn(name, names)

    def test_the_window_still_has_every_route_the_panes_call(self):
        if not window_support.GTK_AVAILABLE:
            self.skipTest("PyGObject/GTK4 unavailable")
        from studio.ui.window import StudioWindow

        missing = sorted(
            name
            for name in route_names_the_panes_call()
            if not callable(getattr(StudioWindow, name, None))
        )
        self.assertEqual(missing, [], "the panes call window routes that no longer exist")


@unittest.skipUnless(window_support.GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class WindowWritesSessionTests(window_support.WindowCase):
    """The window's routes write the session; its listeners feed the panes."""

    def test_a_scan_becomes_the_original_and_convert_s_input(self):
        from studio.ui.convert_page import ConvertPage

        tiff = str(window_support.write_tiff(self.tmp, "roll.tif"))
        heard = []
        self.window.session.listen("original", heard.append)
        self.window.on_scan_complete(tiff)
        self.assertEqual(self.window.session.original, tiff)
        self.assertEqual(heard, [tiff])
        convert = harness.find_instance(self.window, ConvertPage)
        self.assertTrue(harness.find_all(convert, "list-item", "roll.tif"), "Convert never got the input")

    def test_a_conversion_and_a_choice_reach_compare_and_export(self):
        from studio.ui.compare_page import ComparePage
        from studio.ui.export_page import ExportPage

        scan = str(window_support.write_tiff(self.tmp, "scan.tif"))
        positive = str(window_support.write_tiff(self.tmp, "negpy_positive.tif"))
        results = {"negpy": {"status": "pass", "outputs": [positive], "duration": 1.0}}
        self.window.on_convert_complete(results, input_path=scan)
        session = self.window.session
        self.assertEqual(session.convert_input, scan)
        self.assertIs(session.convert_results, results)
        # Compare picked the only output, and Export heard of it.
        self.assertEqual(harness.find_instance(self.window, ComparePage).get_selected_output(), positive)
        self.assertEqual(session.selected_positive, positive)
        export = harness.find_instance(self.window, ExportPage)
        self.assertEqual(len(harness.find_all(export, "list-item", "Ready to export")), 1)

        self.window.on_compare_selection_changed(None)
        self.assertIsNone(session.selected_positive)
        self.assertEqual(len(harness.find_all(export, "list-item", "No positive selected")), 1)

    def test_scan_jobs_is_the_session_s_queue(self):
        self.assertIs(self.window.scan_jobs, self.window.session.scan_jobs)
        self.assertEqual(self.window.scan_jobs.list(), [])


if __name__ == "__main__":
    unittest.main()
