"""Issue #255 — one way to show progress, errors and confirmations.

Every pane reports through the shared controls of ``studio/ui/kit.py``
(River's decisions of 2026-12-25): a finished action raises a toast, an
error is a banner at the top of the pane with its next step, two
destructive actions ask first, progress is one sentence — "N of M
‹things› ‹verb›" — while running, when done and when stopped, and the
scanner's status light always carries its words, also in its
accessible name.

1. ``LegacyCodeTests`` (no display) — no ``Gtk.FileChooserNative`` or
   ``Adw.MessageDialog`` is left, no pane keeps its own toast helper
   (``_notify``/``_toast``) or reaches for the window's private
   ``_show_toast``, and the plain-text helpers live in the kit.
2. ``DeveloperStringTests`` (no display) — no string the app can show
   names an issue number, an ADR or adapter code (``options=``); the
   export manifest's bit-depth note keeps its wording (River, decision
   5).
3. ``ErrorBannerTests`` — stubbed failures in scanning, converting,
   exporting and opening a file each show a banner with its next step,
   found through ``tests/gui_harness.py``; ``Close`` hides it.
4. ``ProgressWordingTests`` — Convert, the Queue (Convert and Apply
   Preset), Scan Jobs and the Edit pane's Apply Preset to All Files
   (issue #401) say the same sentence while running, when done and when
   stopped.
5. ``ConfirmationTests`` — ``Clear Queue`` (both modes) and deleting a
   saved layout ask first and ``Cancel`` changes nothing; removing a
   scan job still does not ask.
6. ``ErrorsAreNotLostTests`` — from the review of PR #402: an error stays
   until its own action starts again, every file or frame that failed is
   counted and named, a failure in a pane that is not in view raises a
   toast, and Library, Calibration and the Preview window have the
   banner too.
7. ``StatusLightAndMarkupTests`` — the scanner light's state is in its
   accessible name; names with ``&`` or ``<`` show exactly in a toast,
   a banner and a dialog, with markup switched off; no visible text
   names an issue, an ADR or ``options=``.

GUI classes skip without a display. Windows are built in-process and
never presented; HOME and XDG folders point at a scratch folder;
converters, the scanner and the export are stubbed, and Python
subprocesses are refused, so no scanner, converter tool or user folder
is touched. Originals are compared byte for byte.

Issue: https://github.com/NRC2021/densilume/issues/255

Run from the repo root:

    GTK_A11Y=none python3 -m unittest tests.test_feedback -v
"""

import ast
import os
import re
import shutil
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from PIL import Image

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tests import file_dialog_support  # noqa: E402
from tests import gui_harness as harness  # noqa: E402

STUDIO = REPO_ROOT / "studio"
_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None

try:
    import gi

    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    from gi.repository import Adw, Gtk  # noqa: F401

    GTK_AVAILABLE = True
except (ImportError, ValueError):  # pragma: no cover - env dependent
    GTK_AVAILABLE = False

#: A name markup would mangle: "&" breaks Pango, "<1>" would vanish.
TRICKY = "Roll & <1>"
#: The five stub converters (the real adapters' names), in row order.
NAMES = ("negpy", "darktable", "negative_vibes", "minilab", "filmscankit")
#: What a healthy V550 looks like to the stubbed scanner probe.
HEALTHY_SCANNER = SimpleNamespace(
    device_name="epkowa:interpreter:001:041", model="Epson Perfection V550 Photo"
)
LEVELS = {"op": "levels", "v": 1, "black": 10, "mid": 1.0, "white": 240}
#: The pane positions of ``window.PAGES`` (Ctrl+1 … Ctrl+8).
PAGE_NUMBERS = {
    "scan": 1, "library": 2, "convert": 3, "compare": 4,
    "export": 5, "queue": 6, "calibration": 7, "edit": 8,
}

_HOME = None
_ENV_PATCH = None


def setUpModule():
    """HOME and the XDG folders point at a scratch folder for the module."""
    global _HOME, _ENV_PATCH
    _HOME = Path(tempfile.mkdtemp(prefix="pn-feedback-home-", dir=_SCRATCH_BASE)).resolve()
    _ENV_PATCH = mock.patch.dict(
        os.environ,
        {
            "HOME": str(_HOME),
            "XDG_CONFIG_HOME": str(_HOME / ".config"),
            "XDG_CACHE_HOME": str(_HOME / ".cache"),
            "XDG_DATA_HOME": str(_HOME / ".local" / "share"),
        },
    )
    _ENV_PATCH.start()


def tearDownModule():
    _ENV_PATCH.stop()
    shutil.rmtree(_HOME, ignore_errors=True)


def make_scratch_dir():
    return Path(tempfile.mkdtemp(prefix="pn-feedback-", dir=_SCRATCH_BASE)).resolve()


def studio_sources():
    """``(path, parsed tree)`` for every module of the app."""
    for path in sorted(STUDIO.rglob("*.py")):
        yield path, ast.parse(path.read_text(), filename=str(path))


# --- 1. the legacy code is gone ---------------------------------------------


class LegacyCodeTests(unittest.TestCase):
    """Source scans: nothing of the old feedback code is left (no display)."""

    def test_no_legacy_file_chooser_or_message_dialog_is_left(self):
        """Gtk.FileDialog and Adw.AlertDialog only (GTK 4.10+, Adw 1.5+)."""
        legacy = {"FileChooserNative", "FileChooserDialog", "FileChooserWidget", "MessageDialog"}
        found = [
            f"{path.relative_to(REPO_ROOT)}:{node.lineno} {node.attr}"
            for path, tree in studio_sources()
            for node in ast.walk(tree)
            if isinstance(node, ast.Attribute) and node.attr in legacy
        ]
        self.assertEqual(found, [], "legacy dialogs still in use")

    def test_no_pane_keeps_its_own_toast_helper(self):
        """One toast path: kit.show_toast, never a private window method.

        (``Settings._notify`` tells settings listeners about a change; it
        is not a toast, so only ``studio/ui`` is checked for the helper.)
        """
        found = []
        for path, tree in studio_sources():
            where = path.relative_to(REPO_ROOT)
            in_ui = "ui" in path.relative_to(STUDIO).parts[:-1]
            for node in ast.walk(tree):
                if (
                    in_ui
                    and isinstance(node, ast.FunctionDef)
                    and node.name in ("_notify", "_toast")
                ):
                    found.append(f"{where}:{node.lineno} def {node.name}")
                elif isinstance(node, ast.Attribute) and node.attr in (
                    "_show_toast", "_toast", "_toast_sink", "set_toast_sink",
                ):
                    found.append(f"{where}:{node.lineno} .{node.attr}")
                elif isinstance(node, ast.Constant) and node.value == "_show_toast":
                    found.append(f"{where}:{node.lineno} hasattr(…, '_show_toast')")
        self.assertEqual(found, [], "a toast helper copy is left")

    def test_the_plain_text_helpers_live_in_the_kit(self):
        self.assertFalse((STUDIO / "ui" / "plain_text.py").exists())
        importers = [
            str(path.relative_to(REPO_ROOT))
            for path, tree in studio_sources()
            for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom) and (node.module or "").endswith("plain_text")
        ]
        self.assertEqual(importers, [])


# --- 2. developer strings ------------------------------------------------------

#: Text only a developer understands: an issue, an ADR, adapter code.
DEVELOPER_TEXT = re.compile(r"issue #|ADR-|options=", re.IGNORECASE)


def _exempt_nodes(path, tree):
    """The export manifest's bit-depth note keeps its wording (River, #255)."""
    exempt = set()
    for node in ast.walk(tree):
        keep = (
            path.name == "export.py"
            and isinstance(node, ast.Assign)
            and any(getattr(t, "id", None) == "_BIT_DEPTH_NOTE_FALLBACK" for t in node.targets)
        ) or (
            path.name == "acquire.py"
            and isinstance(node, ast.FunctionDef)
            and node.name == "scan_16bit_unsupported"
        )
        if keep:
            exempt.update(id(inner) for inner in ast.walk(node))
    return exempt


def _docstrings(tree):
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            body = node.body
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
                found.add(id(body[0].value))
    return found


class DeveloperStringTests(unittest.TestCase):
    """No string the app can show is developer shorthand (no display)."""

    def test_no_string_names_an_issue_an_adr_or_adapter_code(self):
        found = []
        for path, tree in studio_sources():
            skip = _docstrings(tree) | _exempt_nodes(path, tree)
            for node in ast.walk(tree):
                if (
                    isinstance(node, ast.Constant)
                    and isinstance(node.value, str)
                    and id(node) not in skip
                    and DEVELOPER_TEXT.search(node.value)
                ):
                    found.append(f"{path.relative_to(REPO_ROOT)}:{node.lineno} {node.value[:70]!r}")
        self.assertEqual(found, [], "developer text in an app string")

    def test_the_manifest_bit_depth_note_keeps_its_wording(self):
        """River, 2026-12-25: export_manifest.json's note stays as it is.

        The two exemptions above must still hold that wording, so an
        exemption can never outlive the text it was made for.
        """
        from studio import acquire

        kept = {
            path.name: " ".join(
                node.value
                for node in ast.walk(tree)
                if id(node) in _exempt_nodes(path, tree)
                and isinstance(node, ast.Constant)
                and isinstance(node.value, str)
            )
            for path, tree in studio_sources()
            if path.name in ("export.py", "acquire.py")
        }
        self.assertIn("ADR-0006", kept["export.py"])
        self.assertIn("ADR-0006", kept["acquire.py"])
        self.assertIn("ADR-0006", acquire.scan_16bit_unsupported())


# --- the GUI fixture ------------------------------------------------------------


def fake_adapters():
    """Five converter stand-ins: the installed tools are never read."""
    return [
        SimpleNamespace(name=name, description=f"{name} converter", is_available=lambda: True)
        for name in NAMES
    ]


def refuse_subprocess(*_args, **_kwargs):
    raise AssertionError("a test started a subprocess")


class HeldRuns:
    """A stub that waits until the test lets each call finish.

    ``started`` records each call as it begins; :meth:`let` lets that
    many calls finish. Used for converter runs, saves and scans, so a
    test can read the sentence while one item is still running.
    """

    def __init__(self, result=None):
        self.started = []
        self._permits = threading.Semaphore(0)
        self._result = result

    def let(self, count=1):
        for _ in range(count):
            self._permits.release()

    def let_all(self):
        self.let(100)

    def hold(self, record):
        self.started.append(record)
        if not self._permits.acquire(timeout=10):
            raise RuntimeError("the test never let this call finish")

    def __call__(self, *args, **kwargs):
        self.hold(args)
        return self._result(*args, **kwargs)


def converter_result(failing=()):
    """A converter run's result; ``failing`` adapters or files fail."""

    def result(adapter, input_path, _out_dir, _options):
        failed = adapter.name in failing or Path(input_path).name in failing
        return SimpleNamespace(
            exit_code=1 if failed else 0,
            outputs=[],
            warnings=["stub failure"] if failed else [],
            image_stats={},
            duration_seconds=0.1,
        )

    return result


def make_tiff(path, colour=(120, 90, 60)):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (48, 32), colour).save(path, format="TIFF")
    return path


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class _WindowTestCase(unittest.TestCase):
    """Builds the whole window with every outside dependency stubbed."""

    @classmethod
    def setUpClass(cls):
        from gi.repository import Adw, Gtk

        if not Gtk.init_check():
            raise unittest.SkipTest("no display available for GUI tests")
        try:
            Gtk.Window()  # canary: some setups pass init_check but fail here
        except RuntimeError as exc:
            raise unittest.SkipTest(f"display unusable: {exc}")
        cls.Adw = Adw
        cls.Gtk = Gtk

    def setUp(self):
        import studio.ui.convert_page as convert_module
        import studio.ui.queue_page as queue_module

        self.tmp = make_scratch_dir()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.convert_module = convert_module
        self.queue_module = queue_module
        patches = [
            mock.patch.object(convert_module, "get_all_adapters", fake_adapters),
            mock.patch.object(queue_module, "get_all_adapters", fake_adapters),
            mock.patch("subprocess.run", refuse_subprocess),
            mock.patch("subprocess.Popen", refuse_subprocess),
            mock.patch("subprocess.check_output", refuse_subprocess),
        ]
        for patcher in patches:
            patcher.start()
            self.addCleanup(patcher.stop)
        self.originals = {}
        self.addCleanup(self.assert_originals_untouched)

    def assert_originals_untouched(self):
        for path, data in self.originals.items():
            self.assertEqual(path.read_bytes(), data, f"{path.name} was modified")

    def original(self, name, colour=(120, 90, 60)):
        """A TIFF scan whose bytes are checked when the test ends."""
        path = make_tiff(self.tmp / name, colour)
        self.originals[path] = path.read_bytes()
        return path

    def make_window(self, scanners=()):
        from studio.settings import Settings
        from studio.ui.window import StudioWindow
        from tests.startup_support import stub_startup_probes, wait_for_startup

        stub_startup_probes(self, scanners=scanners)
        window = StudioWindow(settings=Settings(path=self.tmp / "settings.json"))
        self.addCleanup(window.destroy)
        self.assertTrue(wait_for_startup(window), "startup never finished")
        return window

    def show(self, window, page_id):
        """Switch to a pane with its Ctrl+<n> action; return the pane."""
        from studio.ui.calibration_page import CalibrationPage
        from studio.ui.convert_page import ConvertPage
        from studio.ui.edit_page import EditPage
        from studio.ui.export_page import ExportPage
        from studio.ui.library_page import LibraryPage
        from studio.ui.queue_page import QueuePage
        from studio.ui.scan_page import ScanPage

        classes = {
            "scan": ScanPage, "library": LibraryPage, "convert": ConvertPage,
            "export": ExportPage, "queue": QueuePage, "calibration": CalibrationPage,
            "edit": EditPage,
        }
        window.activate_action(f"win.page-{PAGE_NUMBERS[page_id]}", None)
        harness.wait_idle()
        page = harness.find_instance(window, classes[page_id])
        self.assertTrue(harness.is_reachable(page))
        return page

    def wait_for_text(self, root, text, timeout=10.0):
        self.assertTrue(
            harness.wait_until(lambda: harness.shows_text(root, text), timeout=timeout),
            f"never showed {text!r}; shown: {harness.visible_texts(root)[-12:]}",
        )

    def wait_for_banner(self, root, timeout=10.0):
        self.assertTrue(
            harness.wait_until(lambda: harness.banner_texts(root), timeout=timeout),
            "no error banner appeared",
        )
        return harness.banner_texts(root)

    def choose_in_dialog(self, control, *paths):
        """Click ``control``, then pick ``paths`` in its (stand-in) file dialog."""
        with file_dialog_support.fake_file_dialogs() as dialogs:
            harness.click(control)
        dialogs.last.choose(*paths)
        harness.wait_idle()
        return dialogs.last


# --- 3. error banners -------------------------------------------------------------


class ErrorBannerTests(_WindowTestCase):
    """A failure is a banner at the top of its pane, with the next step."""

    def assert_one_banner(self, page, problem, next_step):
        self.assertEqual(harness.banner_texts(page), [f"{problem} {next_step}"])
        harness.close_banner(page)
        self.assertEqual(harness.banner_texts(page), [], "Close must hide the banner")

    def test_a_failed_scan_shows_a_banner_with_the_next_step(self):
        import studio.acquire as acquire_module
        import studio.ui.scan_page as scan_module

        def broken_scan(output_path, **_kwargs):
            raise acquire_module.AcquisitionError(f"lamp error {TRICKY}")

        window = self.make_window(scanners=[HEALTHY_SCANNER])
        scan = self.show(window, "scan")
        self.choose_in_dialog(harness.find(scan, "list-item", "Save to…"), self.tmp / "roll.tiff")
        with mock.patch.object(scan_module, "scan_8bit", broken_scan):
            harness.click(harness.find_labelled(scan, "button", "Start Scan"))
            self.wait_for_banner(scan)
        self.assertFalse(harness.find_instance(scan, self.Adw.Banner).get_use_markup())
        self.assert_one_banner(
            scan, f"Scan failed: lamp error {TRICKY}.", scan_module.SCAN_FAILED_NEXT_STEP
        )
        self.assertFalse((self.tmp / "roll.tiff").exists())

    def test_a_failed_conversion_shows_a_banner_with_the_next_step(self):
        window = self.make_window()
        convert = self.show(window, "convert")
        convert.set_input_path(str(self.original("scan.tiff")))
        with mock.patch.object(
            self.convert_module,
            "run_with_recovery",
            side_effect=converter_result(failing={"darktable"}),
        ):
            harness.click(harness.find(convert, "button", "Convert"))
            self.wait_for_banner(convert)
        self.assert_one_banner(
            convert, "darktable failed.", self.convert_module.CONVERSION_FAILED_NEXT_STEP
        )

    def test_a_failed_export_shows_a_banner_with_the_next_step(self):
        import studio.ui.export_page as export_module

        window = self.make_window()
        export = self.show(window, "export")
        scan = self.original("scan.tiff")
        positive = self.original("positive.tiff", (30, 60, 90))
        export.set_export_data(str(scan), str(positive), {})
        destination = self.tmp / "archives"
        destination.mkdir()
        self.choose_in_dialog(harness.find(export, "list-item", "Choose destination…"), destination)
        with mock.patch("studio.export.export_scan", side_effect=OSError("No space left on device")):
            harness.click(harness.find_labelled(export, "button", "Export Archive"))
            self.wait_for_banner(export)
        self.assert_one_banner(
            export, "Export failed: No space left on device.", export_module.EXPORT_FAILED_NEXT_STEP
        )

    def test_a_file_that_cannot_be_opened_shows_a_banner_with_the_next_step(self):
        import studio.ui.edit_page as edit_module

        broken = self.tmp / f"{TRICKY}.tif"
        broken.write_bytes(b"not a tiff at all")
        self.originals[broken] = broken.read_bytes()
        window = self.make_window()
        edit = self.show(window, "edit")
        with mock.patch("studio.render.render_proxy", side_effect=lambda image, recipe: image):
            self.choose_in_dialog(harness.find(edit, "button", edit_module.OPEN_FILES_LABEL), broken)
            [banner] = self.wait_for_banner(edit)
        self.assertTrue(banner.startswith(f"Could not open {broken.name}: "), banner)
        self.assertTrue(banner.endswith(edit_module.OPEN_FAILED_NEXT_STEP), banner)
        harness.close_banner(edit)
        self.assertEqual(harness.banner_texts(edit), [])


# --- 4. one sentence for progress -----------------------------------------------


class ProgressWordingTests(_WindowTestCase):
    """Running, done and stopped: the same sentence (River, 2026-12-25)."""

    def test_convert_counts_converters_finished(self):
        held = HeldRuns(converter_result(failing={"darktable"}))
        self.addCleanup(held.let_all)
        patcher = mock.patch.object(self.convert_module, "run_with_recovery", side_effect=held)
        patcher.start()
        self.addCleanup(patcher.stop)
        window = self.make_window()
        toasts = harness.collect_toasts(window)
        convert = self.show(window, "convert")
        convert.set_input_path(str(self.original("scan.tiff")))
        run = harness.find(convert, "button", "Convert")

        harness.click(run)
        self.assertTrue(harness.wait_until(lambda: held.started))
        self.wait_for_text(convert, "0 of 5 converters finished…")
        window.activate_action("win.cancel", None)  # Escape: stop between converters
        held.let(1)
        stopped = (
            "Stopped — 1 of 5 converters finished. "
            "The converter already running finished first."
        )
        self.wait_for_text(convert, stopped)
        self.assertIn(stopped, toasts)

        harness.click(run)
        self.assertTrue(harness.wait_until(lambda: len(held.started) == 2))
        held.let(1)
        self.wait_for_text(convert, "1 of 5 converters finished…")
        held.let_all()
        done = "Done — 4 of 5 converters finished, 1 failed"
        self.wait_for_text(convert, done)
        self.assertIn(done, toasts)

    def test_the_queue_counts_files_converted(self):
        held = HeldRuns(converter_result(failing={"b.tiff"}))
        self.addCleanup(held.let_all)
        patcher = mock.patch.object(self.queue_module, "run_with_recovery", side_effect=held)
        patcher.start()
        self.addCleanup(patcher.stop)
        window = self.make_window()
        toasts = harness.collect_toasts(window)
        window.handle_opened_files(
            [str(self.original("a.tiff")), str(self.original("b.tiff", (10, 20, 30)))]
        )
        queue = self.show(window, "queue")
        # One converter, so each file is one conversion.
        harness.toggle(harness.find(queue, "checkbox", "darktable converter"), False)
        run = harness.find_labelled(queue, "button", "Run Queue")

        harness.click(run)
        self.assertTrue(harness.wait_until(lambda: held.started))
        self.wait_for_text(queue, "0 of 2 files converted…")
        window.activate_action("win.cancel", None)  # Escape
        held.let(1)
        stopped = (
            "Stopped — 1 of 2 files converted. "
            "The conversion already running finished first."
        )
        self.wait_for_text(queue, stopped)
        self.assertIn(stopped, toasts)

        held.let_all()
        harness.click(run)
        done = "Done — 1 of 2 files converted, 1 failed"
        self.wait_for_text(queue, done)
        self.assertIn(done, toasts)

    def test_apply_preset_counts_files_saved(self):
        from studio import edit_io, presets

        presets.save_preset(presets.default_presets_dir(), "Warm", [LEVELS])
        real_save = edit_io.save_edit
        held = HeldRuns(real_save)
        self.addCleanup(held.let_all)
        patcher = mock.patch("studio.edit_io.save_edit", side_effect=held)
        patcher.start()
        self.addCleanup(patcher.stop)
        window = self.make_window()
        toasts = harness.collect_toasts(window)
        queue = self.show(window, "queue")
        harness.click(harness.find_labelled(queue, "toggle-button", "Apply Preset"))
        self.choose_in_dialog(
            harness.find(queue, "button", "Add Files…"),
            self.original("a.tiff"),
            self.original("b.tiff", (10, 20, 30)),
        )
        # The preset list refreshes when it is mapped, and a test window
        # never maps, so the run starts through the pane's public call.
        queue.apply_preset("Warm")
        self.assertTrue(harness.wait_until(lambda: held.started))
        self.wait_for_text(queue, "0 of 2 files saved…")
        harness.click(harness.find(queue, "button", "Stop applying"))
        held.let(1)
        stopped = "Stopped — 1 of 2 files saved. The file already running finished first."
        self.wait_for_text(queue, stopped)
        self.assertIn(stopped, toasts)

        held.let_all()
        queue.apply_preset("Warm")
        self.wait_for_text(queue, "Done — 2 of 2 files saved")
        self.assertIn("Done — 2 of 2 files saved", toasts)

    def test_the_edit_pane_counts_files_saved_like_the_queue(self):
        """Issue #401: ``Apply Preset to All Files…`` had its own wording."""
        from studio import edit_io, presets

        presets.save_preset(presets.default_presets_dir(), "Warm", [LEVELS])
        broken = self.original("b.tiff", (10, 20, 30))
        failing = [False]

        def save(source, *args, **kwargs):
            if failing[0] and Path(source) == broken:
                return {"ok": False, "message": "disk full", "path": str(source)}
            return real_save(source, *args, **kwargs)

        real_save = edit_io.save_edit
        held = HeldRuns(save)
        self.addCleanup(held.let_all)
        patcher = mock.patch("studio.edit_io.save_edit", side_effect=held)
        patcher.start()
        self.addCleanup(patcher.stop)
        window = self.make_window()
        edit = self.show(window, "edit")
        edit.open_files([str(self.original("a.tiff")), str(broken)])

        edit.apply_preset_to_all("Warm")
        self.wait_for_text(edit, "0 of 2 files saved…")
        self.assertTrue(harness.wait_until(lambda: held.started))
        harness.click(harness.find_labelled(edit, "button", "Stop"))
        held.let(1)
        self.wait_for_text(
            edit,
            "Stopped — 1 of 2 files saved. The file already running finished first.",
        )

        held.let_all()
        failing[0] = True
        edit.apply_preset_to_all("Warm")
        self.wait_for_text(edit, "Done — 1 of 2 files saved, 1 failed")

    def test_scan_jobs_count_exposures_scanned(self):
        import studio.acquire as acquire_module
        from studio import jobs
        from studio.ui.scan_jobs_view import ScanJobsView
        from tests.test_scan_jobs_view import make_exposure

        held = HeldRuns()
        self.addCleanup(held.let_all)

        def held_scan(output_path, area_mm, *args, **kwargs):
            held.hold(output_path)
            make_tiff(output_path)
            return {"exit_code": 0, "output_path": str(output_path)}

        for name, stub in (("scan_frame", held_scan), ("scan_frames", refuse_subprocess)):
            patcher = mock.patch.object(acquire_module, name, stub)
            patcher.start()
            self.addCleanup(patcher.stop)
        window = self.make_window()
        toasts = harness.collect_toasts(window)
        window.add_scan_job(
            jobs.ScanJob(
                name="roll",
                exposures=[make_exposure(), make_exposure(brightness=10)],
                output={"dir": str(self.tmp / "jobs")},
            )
        )
        queue = self.show(window, "queue")
        harness.click(harness.find_labelled(queue, "toggle-button", "Scan Jobs"))
        # The list refreshes when it is mapped; a test window never maps.
        harness.find_instance(queue, ScanJobsView).refresh()
        run = harness.find_labelled(queue, "button", "Run Scan Jobs")

        harness.click(run)
        self.assertTrue(harness.wait_until(lambda: held.started))
        self.wait_for_text(queue, "0 of 2 exposures scanned…")
        harness.click(harness.find(queue, "button", "Stop scan jobs"))
        held.let(1)
        stopped = (
            "Stopped — 1 of 2 exposures scanned. "
            "The exposure already running finished first."
        )
        self.wait_for_text(queue, stopped)
        self.assertIn(stopped, toasts)

        held.let_all()
        harness.click(run)
        self.wait_for_text(queue, "Done — 2 of 2 exposures scanned")
        self.assertIn("Done — 2 of 2 exposures scanned", toasts)


# --- 5. confirmations ---------------------------------------------------------------


class ConfirmationTests(_WindowTestCase):
    """Two destructive actions ask; Cancel changes nothing (River, 2026-12-25)."""

    def assert_rows(self, page, names, present):
        for name in names:
            rows = harness.find_all(page, "list-item", name, reachable=True)
            self.assertEqual(bool(rows), present, f"row {name!r} present={bool(rows)}")

    def ask_and_cancel_then_confirm(self, window, page, names):
        """Clear Queue asks; Cancel keeps the rows; Clear Queue clears them."""
        import studio.ui.queue_page as queue_module

        clear = harness.find(page, "button", queue_module.CLEAR_QUEUE_LABEL)
        harness.click(clear)
        dialog = harness.visible_dialog(window)
        self.assertIsInstance(dialog, self.Adw.AlertDialog)
        self.assertEqual(dialog.get_heading(), "Clear the queue?")
        self.assertEqual(
            dialog.get_body(),
            f"{len(names)} files leave the list. The files themselves are not touched.",
        )
        harness.respond(dialog, "Cancel")
        self.assertIsNone(harness.visible_dialog(window))
        self.assert_rows(page, names, present=True)

        harness.click(clear)
        harness.respond(harness.visible_dialog(window), queue_module.CLEAR_QUEUE_LABEL)
        self.assertIsNone(harness.visible_dialog(window))
        self.assert_rows(page, names, present=False)
        # An empty list has nothing to lose: nothing is asked.
        harness.click(clear)
        self.assertIsNone(harness.visible_dialog(window))

    def test_clear_queue_asks_in_convert_mode(self):
        window = self.make_window()
        names = ["a.tiff", "b.tiff"]
        window.handle_opened_files([str(self.original(name)) for name in names])
        queue = self.show(window, "queue")
        self.ask_and_cancel_then_confirm(window, queue, names)

    def test_clear_queue_asks_in_apply_preset_mode(self):
        window = self.make_window()
        queue = self.show(window, "queue")
        harness.click(harness.find_labelled(queue, "toggle-button", "Apply Preset"))
        names = ["a.tiff", "b.tiff"]
        self.choose_in_dialog(
            harness.find(queue, "button", "Add Files…"),
            *[self.original(name) for name in names],
        )
        self.ask_and_cancel_then_confirm(window, queue, names)

    def test_removing_a_scan_job_does_not_ask(self):
        from studio import jobs
        from studio.ui.scan_jobs_view import ScanJobsView

        window = self.make_window()
        window.add_scan_job(jobs.ScanJob(name="roll", exposures=[{}], output={}))
        queue = self.show(window, "queue")
        harness.click(harness.find_labelled(queue, "toggle-button", "Scan Jobs"))
        harness.find_instance(queue, ScanJobsView).refresh()
        row = harness.find(queue, "list-item", "roll")
        row.get_parent().select_row(row)
        harness.click(harness.find(queue, "button", "Remove job"))
        self.assertIsNone(harness.visible_dialog(window))
        self.assertEqual(window.scan_jobs.list(), [])

    def test_deleting_a_saved_layout_asks(self):
        from studio import layouts
        from studio.settings import Settings
        from studio.ui.preview_window import PreviewWindow

        name = f"Holder {TRICKY}"
        layout_file = layouts.save_layout(
            layouts.default_layouts_dir(), name, "Flatbed", [(10.0, 10.0, 36.0, 24.0)]
        )
        self.assertTrue(str(layout_file).startswith(str(_HOME)), "the layout left the scratch HOME")
        window = PreviewWindow(settings=Settings(path=self.tmp / "settings.json"))
        self.addCleanup(window.destroy)
        dropdown = harness.find(window, "combo-box", "Saved layouts")
        model = dropdown.get_model()
        labels = [model.get_string(index) for index in range(model.get_n_items())]
        harness.set_value(dropdown, labels.index(name))
        delete = harness.find(window, "button", "Delete layout")

        harness.click(delete)
        dialog = harness.visible_dialog(window)
        self.assertIsInstance(dialog, self.Adw.AlertDialog)
        self.assertFalse(dialog.get_heading_use_markup())
        self.assertEqual(dialog.get_heading(), f'Delete layout "{name}"?')
        self.assertIn(f'Delete layout "{name}"?', harness.dialog_texts(dialog))
        harness.respond(dialog, "Cancel")
        self.assertTrue(layout_file.is_file(), "Cancel deleted the layout")

        harness.click(delete)
        harness.respond(harness.visible_dialog(window), "Delete")
        self.assertFalse(layout_file.exists())
        self.assertTrue(harness.shows_text(window, f'Layout "{name}" deleted.'))


# --- 6. errors are not lost (the review of PR #402) --------------------------------


class ErrorsAreNotLostTests(_WindowTestCase):
    """What went wrong stays in sight, complete, until it is dealt with."""

    def run_with(self, **stub):
        patcher = mock.patch.object(
            self.queue_module if stub.pop("queue", False) else self.convert_module,
            "run_with_recovery",
            **stub,
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def unreadable(self, name):
        path = self.tmp / name
        path.write_bytes(b"not a tiff at all")
        self.originals[path] = path.read_bytes()
        return path

    def cut_short(self, name):
        """A TIFF whose header reads but whose picture does not."""
        path = make_tiff(self.tmp / name)
        whole = path.read_bytes()
        path.write_bytes(whole[: len(whole) // 2])
        return path, whole

    # --- an error belongs to its own action ---

    def test_running_the_queue_keeps_the_scan_jobs_error(self):
        import studio.acquire as acquire_module
        from studio import jobs
        from studio.ui.scan_jobs_view import ScanJobsView
        from tests.test_scan_jobs_view import make_exposure

        def broken_scan(*_args, **_kwargs):
            raise acquire_module.AcquisitionError("lamp error")

        patcher = mock.patch.object(acquire_module, "scan_frame", broken_scan)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.run_with(queue=True, side_effect=converter_result(failing={"a.tiff"}))
        window = self.make_window()
        window.add_scan_job(
            jobs.ScanJob(
                name="roll",
                exposures=[make_exposure()],
                output={"dir": str(self.tmp / "jobs")},
            )
        )
        window.handle_opened_files([str(self.original("a.tiff")), str(self.original("b.tiff"))])
        queue = self.show(window, "queue")
        harness.click(harness.find_labelled(queue, "toggle-button", "Scan Jobs"))
        harness.find_instance(queue, ScanJobsView).refresh()
        harness.click(harness.find_labelled(queue, "button", "Run Scan Jobs"))
        [scan_error] = self.wait_for_banner(queue)
        self.assertIn("lamp error", scan_error)

        harness.click(harness.find_labelled(queue, "toggle-button", "Convert"))
        run = harness.find_labelled(queue, "button", "Run Queue")
        harness.click(run)
        self.assertEqual(harness.banner_texts(queue), [scan_error])
        self.wait_for_text(queue, "Done — 1 of 2 files converted, 1 failed")
        [queue_error] = harness.banner_texts(queue)
        self.assertTrue(queue_error.startswith("2 conversions failed"), queue_error)
        harness.close_banner(queue)
        self.assertEqual(harness.banner_texts(queue), [scan_error])

    def test_saving_keeps_the_error_of_a_file_that_did_not_open(self):
        window = self.make_window()
        edit = self.show(window, "edit")
        with mock.patch("studio.render.render_proxy", side_effect=lambda image, recipe: image):
            edit.open_files([str(self.unreadable("bad.tif")), str(self.original("good.tif"))])
            [error] = harness.banner_texts(edit)
            self.assertTrue(harness.wait_until(lambda: edit.get_current_base() is not None))
            self.assertTrue(edit.save_current(run_sync=True)["ok"])
        self.assertEqual(harness.banner_texts(edit), [error])

    # --- opening files in Edit ---

    def test_every_file_that_cannot_be_opened_is_named(self):
        import studio.ui.edit_page as edit_module

        def refuse(path, *args):
            if Path(path).name in ("a.tif", "b.tif"):
                raise ValueError(f"{Path(path).name} is no TIFF")
            return real(path, *args)

        real = edit_module.edit_io.file_target
        window = self.make_window()
        edit = self.show(window, "edit")
        files = [str(self.original(name)) for name in ("a.tif", "b.tif", "c.tif")]
        with mock.patch.object(edit_module.edit_io, "file_target", refuse), mock.patch(
            "studio.render.render_proxy", side_effect=lambda image, recipe: image
        ):
            self.assertEqual(edit.open_files(files), 1)
            self.assertEqual(
                harness.banner_texts(edit),
                [
                    "2 files could not be opened: a.tif, b.tif. "
                    + edit_module.OPEN_SEVERAL_FAILED_NEXT_STEP
                ],
            )
            details = harness.owner(
                harness.find_instance(edit, self.Adw.Banner), self.Adw.Bin
            ).get_tooltip_text()
            self.assertEqual(
                details.splitlines(),
                [
                    "Could not open a.tif: a.tif is no TIFF",
                    "Could not open b.tif: b.tif is no TIFF",
                ],
            )
            self.assertTrue(harness.wait_until(lambda: edit.get_current_base() is not None))

    def test_opening_a_repaired_file_again_loads_it(self):
        path, whole = self.cut_short("scan.tif")
        window = self.make_window()
        edit = self.show(window, "edit")
        with mock.patch("studio.render.render_proxy", side_effect=lambda image, recipe: image):
            edit.open_files([str(path)])
            [first] = self.wait_for_banner(edit)
            self.assertTrue(first.startswith("Could not open scan.tif: "), first)

            # Still broken: opening it again says so again.
            edit.open_files([str(path)])
            self.assertEqual(self.wait_for_banner(edit), [first])

            path.write_bytes(whole)
            self.assertEqual(edit.open_files([str(path)]), 0, "it is in the list already")
            self.assertTrue(harness.wait_until(lambda: edit.get_current_base() is not None))
        self.assertEqual(harness.banner_texts(edit), [])

    # --- a pane that is not in view ---

    def test_a_failure_in_another_pane_raises_a_toast(self):
        import studio.ui.export_page as export_module

        started, finish = threading.Event(), threading.Event()
        self.addCleanup(finish.set)

        def slow_failure(*_args, **_kwargs):
            started.set()
            finish.wait(10)
            raise OSError("No space left on device")

        window = self.make_window()
        toasts = harness.collect_toasts(window)
        export = self.show(window, "export")
        export.set_export_data(
            str(self.original("scan.tiff")), str(self.original("positive.tiff")), {}
        )
        (self.tmp / "archives").mkdir()
        self.choose_in_dialog(
            harness.find(export, "list-item", "Choose destination…"), self.tmp / "archives"
        )
        text = "Export failed: No space left on device — see the Export pane"
        with mock.patch("studio.export.export_scan", side_effect=slow_failure):
            harness.click(harness.find_labelled(export, "button", "Export Archive"))
            self.assertTrue(harness.wait_until(started.is_set))
            self.show(window, "scan")
            finish.set()
            self.assertTrue(harness.wait_until(lambda: text in toasts), toasts)
            self.show(window, "export")
            self.assertEqual(
                harness.banner_texts(export),
                [
                    "Export failed: No space left on device. "
                    + export_module.EXPORT_FAILED_NEXT_STEP
                ],
            )
            # In view, the banner says it and no toast repeats it.
            del toasts[:]
            harness.click(harness.find_labelled(export, "button", "Export Archive"))
            self.wait_for_banner(export)
        self.assertEqual([toast for toast in toasts if "failed" in toast], [])

    # --- counts and summaries ---

    def test_an_unreadable_preset_file_removes_the_last_done(self):
        from studio import presets

        presets.save_preset(presets.default_presets_dir(), "Warm", [LEVELS])
        window = self.make_window()
        queue = self.show(window, "queue")
        harness.click(harness.find_labelled(queue, "toggle-button", "Apply Preset"))
        self.choose_in_dialog(
            harness.find(queue, "button", "Add Files…"), self.original("a.tiff")
        )
        broken = self.tmp / "broken.json"
        broken.write_text("{oops")
        for apply in (
            lambda: queue.apply_settings_file(str(broken)),
            lambda: queue.apply_preset("No such preset"),
        ):
            queue.apply_preset("Warm", run_sync=True)
            self.wait_for_text(queue, "Done — 1 of 1 file saved")
            apply()
            self.assertEqual(len(harness.banner_texts(queue)), 1)
            self.assertFalse(harness.shows_text(queue, "Done — 1 of 1 file saved"))

    def test_a_frame_that_was_not_cut_out_is_counted_and_named(self):
        real_extract = self.convert_module.extract_frame

        def extract(source, box, output):
            if Path(output).stem == "frame_02":
                return {"success": False, "error": "No space left on device", "path": None}
            return real_extract(source, box, output)

        boxes = [{"x0": 12 * i, "y0": 0, "x1": 12 * i + 12, "y1": 32} for i in range(4)]
        found = {"frames": boxes, "orientation": "horizontal", "count": 4, "error": None}
        self.run_with(side_effect=converter_result(failing={"frame_03.tif"}))
        window = self.make_window()
        toasts = harness.collect_toasts(window)
        convert = self.show(window, "convert")
        convert.set_input_path(str(self.original("strip.tiff")))
        for name in NAMES:
            box = harness.find(convert, "checkbox", f"{name} converter")
            harness.toggle(box, name == "darktable")
        with mock.patch.object(
            self.convert_module, "detect_frames", lambda path: found
        ), mock.patch.object(self.convert_module, "extract_frame", extract):
            harness.click(harness.find(convert, "list-item", "Detect frames"))
            harness.wait_idle()
            harness.click(harness.find_labelled(convert, "button", "Convert Selected Frames"))
            done = "Done — 2 of 4 conversions finished, 2 failed"
            self.wait_for_text(convert, done)
        self.assertIn(done, toasts)
        [banner] = harness.banner_texts(convert)
        self.assertEqual(
            banner,
            "frame_02 could not be cut out of the scan; frame_03 · darktable failed. "
            + self.convert_module.CONVERSION_FAILED_NEXT_STEP,
        )

    def test_a_long_list_of_failures_names_a_few_and_counts_the_rest(self):
        names = [f"frame_{number:02d}" for number in range(1, 21)]
        problem = self.convert_module.kit.list_names(names)
        self.assertTrue(problem.endswith("frame_06 and 14 more"), problem)

    def test_clear_queue_waits_for_a_running_queue(self):
        held = HeldRuns(converter_result())
        self.addCleanup(held.let_all)
        self.run_with(queue=True, side_effect=held)
        window = self.make_window()
        window.handle_opened_files([str(self.original("a.tiff")), str(self.original("b.tiff"))])
        queue = self.show(window, "queue")
        clear = harness.find(queue, "button", self.queue_module.CLEAR_QUEUE_LABEL)
        self.assertTrue(clear.get_sensitive())
        harness.click(harness.find_labelled(queue, "button", "Run Queue"))
        self.assertTrue(harness.wait_until(lambda: held.started))
        self.assertFalse(clear.get_sensitive())
        queue.clear_queue()  # a question that was still open is answered late
        held.let_all()
        self.wait_for_text(queue, "Done — 2 of 2 files converted")
        self.assertTrue(clear.get_sensitive())

    # --- the panes that had no banner ---

    def test_a_library_folder_that_is_gone_shows_a_banner(self):
        import studio.ui.library_page as library_module

        folder = self.tmp / "roll"
        folder.mkdir()
        window = self.make_window()
        library = self.show(window, "library")
        self.assertEqual(harness.banner_texts(library), [], "no error before it is used")
        [row] = [
            row
            for row in harness.find_all(library, "list-item", reachable=True)
            if row.get_subtitle() == "Click to choose a different directory"
        ]
        self.choose_in_dialog(row, folder)
        folder.rmdir()
        refresh = harness.find_labelled(library, "button", "Refresh")
        harness.click(refresh)
        self.assertEqual(
            harness.banner_texts(library),
            [f"The folder {folder} does not exist. {library_module.FOLDER_FAILED_NEXT_STEP}"],
        )
        folder.mkdir()
        harness.click(refresh)
        self.assertEqual(harness.banner_texts(library), [])

    def test_calibration_errors_show_a_banner(self):
        import studio.ui.calibration_page as calibration_module

        window = self.make_window()
        calibration = self.show(window, "calibration")
        calibration.set_input_path(str(self.unreadable("bad.tif")))
        [banner] = harness.banner_texts(calibration)
        self.assertTrue(banner.startswith("Could not open bad.tif: "), banner)

        harness.click(harness.find_labelled(calibration, "button", "Measure Dmin"))
        [banner] = harness.banner_texts(calibration)
        self.assertTrue(banner.startswith("Measurement failed: "), banner)
        harness.close_banner(calibration)
        harness.close_banner(calibration)

        calibration.set_input_path(str(self.original("scan.tiff")))
        harness.click(harness.find_labelled(calibration, "button", "Measure Dmin"))
        self.assertEqual(harness.banner_texts(calibration), [])
        harness.click(harness.find(calibration, "button", "Save darktable XMP preset"))
        [banner] = harness.banner_texts(calibration)
        self.assertTrue(banner.startswith("The preset template is missing: "), banner)
        self.assertTrue(banner.endswith(calibration_module.TEMPLATE_MISSING_NEXT_STEP))


# --- 7. the status light, names, and visible text ----------------------------------


class StatusLightAndMarkupTests(_WindowTestCase):
    """What a person and a screen reader see, exactly."""

    def test_the_scanner_light_state_is_in_its_accessible_name(self):
        ready = self.make_window(scanners=[HEALTHY_SCANNER])
        scan = self.show(ready, "scan")
        light = harness.find(scan, "img", "Scanner status: Epson Perfection V550 — Ready")
        self.assertTrue(light.has_css_class("success"))
        self.assertTrue(harness.shows_text(scan, "Epson Perfection V550 — Ready"))

        none = self.make_window(scanners=())
        scan = self.show(none, "scan")
        light = harness.find(scan, "img", "Scanner status: No scanner detected")
        self.assertTrue(light.has_css_class("error"))
        self.assertTrue(harness.shows_text(scan, "No scanner detected"))

    def test_a_name_with_markup_characters_shows_exactly_in_a_toast(self):
        window = self.make_window()
        scan = self.original(f"{TRICKY}.tif")
        with file_dialog_support.fake_file_dialogs() as dialogs:
            window.activate_action("win.open-file", None)  # Ctrl+O
        dialogs.last.choose(scan)
        harness.wait_idle()
        message = f"Opened {scan.name}"
        labels = [
            widget
            for widget in harness.walk(window)
            if isinstance(widget, self.Gtk.Label) and widget.get_text() == message
        ]
        self.assertTrue(labels, f"no toast shows {message!r}")
        self.assertTrue(all(not label.get_use_markup() for label in labels))
        self.assertTrue(harness.shows_text(window, message))

    def test_no_visible_text_names_an_issue_an_adr_or_adapter_code(self):
        window = self.make_window(scanners=[HEALTHY_SCANNER])
        found = []
        for widget in harness.walk(window):
            texts = [widget.get_tooltip_text()]
            if isinstance(widget, self.Gtk.Label):
                texts.append(widget.get_text())
            if isinstance(widget, self.Adw.PreferencesRow):
                texts.append(widget.get_title())
            if isinstance(widget, self.Adw.ActionRow):
                texts.append(widget.get_subtitle())
            if isinstance(widget, self.Adw.PreferencesGroup):
                texts.extend([widget.get_title(), widget.get_description()])
            found.extend(
                f"{type(widget).__name__}: {text!r}"
                for text in texts
                if text and DEVELOPER_TEXT.search(text)
            )
        self.assertEqual(found, [])


if __name__ == "__main__":
    unittest.main()
