"""Raw archive UI — the Edit pane opener and the Export pane switch (issue #112).

GUI tests (skipped without a display, like
``tests/test_edit_page.py::EditPageTests``). ``render_proxy`` is
stubbed so no test waits on rendering, and saves run with
``run_sync=True`` so no main loop is needed. Around every Edit-pane
action the tests byte-compare every file inside the archive folder
(decision D9: an archive is never written to) and byte-compare the
original scan as well — originals are never modified. The one byte
the corruption test flips on purpose counts as its own setup, and the
opener must then still write nothing. The export-page path stubs
``export_raw_archive`` and runs its worker inline. No scanner and no
installed converter is ever touched.

Issue: https://github.com/NRC2021/densilume/issues/112

Run from the repo root:

    python3 -m unittest tests.test_raw_archive_ui -v
"""

import hashlib
import os
import shutil
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tests import gui_harness  # noqa: E402

from studio import recipe as recipes  # noqa: E402
from studio.raw_archive import (  # noqa: E402
    CHECKSUM_FAILED_NEXT_STEP,
    OPENED_NOTE,
    export_raw_archive,
)
from tests import gui_harness as harness  # noqa: E402

_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None

LEVELS = {"op": "levels", "v": 1, "black": 10, "mid": 1.0, "white": 240}


def make_scratch_dir() -> Path:
    """A private throwaway directory for one test."""
    return Path(tempfile.mkdtemp(prefix="pn-raw-archive-ui-", dir=_SCRATCH_BASE)).resolve()


def snapshot_tree(root: Path) -> dict:
    """``{relative path: file bytes}`` for every file under ``root``."""
    return {
        file_path.relative_to(root).as_posix(): file_path.read_bytes()
        for file_path in sorted(root.rglob("*"))
        if file_path.is_file()
    }


class _InlineThread:
    """A worker that runs its target inline (no main loop needed)."""

    def __init__(self, target=None, **_kwargs):
        self._target = target

    def start(self):
        self._target()


class _GuiMixin:
    """Skip when the display cannot open (the test_edit_page pattern)."""

    @classmethod
    def setUpClass(cls):
        try:
            import gi

            gi.require_version("Gtk", "4.0")
            gi.require_version("Adw", "1")
            from gi.repository import Adw, Gtk
        except Exception as exc:  # pragma: no cover - env dependent
            raise unittest.SkipTest(f"GTK/libadwaita unavailable: {exc}")
        if not Gtk.init_check():
            raise unittest.SkipTest("no display available for GUI wiring tests")
        try:
            Gtk.Window()  # canary: some setups pass init_check but fail here
        except RuntimeError as exc:
            raise unittest.SkipTest(f"display unusable: {exc}")
        cls.Adw = Adw
        cls.Gtk = Gtk


class RawArchiveUiTests(_GuiMixin, unittest.TestCase):
    """Opening and re-editing a raw archive in the Edit pane (issue #112)."""

    def setUp(self):
        from PIL import Image

        from studio.ui.edit_page import EditPage

        self.tmp = make_scratch_dir()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.scan = self.tmp / "scan.tiff"
        Image.new("RGB", (32, 24), (120, 90, 60)).save(self.scan, format="TIFF")
        self.recipe = recipes.exposure_to_recipe(
            {"levels": (10, 1.2, 240)}, source=recipes.source_from_file(self.scan)
        )
        recipes.save_sidecar(self.recipe, self.scan)
        self.archive = self.tmp / "roll_01"
        result = export_raw_archive(str(self.scan), str(self.archive))
        if not result["ok"]:
            self.fail(f"raw archive export failed: {result['message']}")
        self.scan_bytes = self.scan.read_bytes()
        self.archive_bytes = snapshot_tree(self.archive)
        self.patches = [
            mock.patch("studio.render.render_proxy", side_effect=lambda image, recipe: image),
        ]
        for patch in self.patches:
            patch.start()
            self.addCleanup(patch.stop)
        # Opening the archive loads its scan on a worker thread: let that
        # land here, never in a later test (#403).
        gui_harness.finish_work_before_cleanup(self)
        self.page = EditPage(presets_dir=self.tmp / "presets")

    def tearDown(self):
        self.assertEqual(
            snapshot_tree(self.archive),
            self.archive_bytes,
            "a file inside the archive folder was modified",
        )
        self.assertEqual(
            self.scan.read_bytes(), self.scan_bytes, "the original scan was modified"
        )

    def _recipe(self, *ops):
        return recipes.Recipe(ops=list(ops))

    def _open(self, item):
        return self.page.open_files([str(item)])

    # --- opening + saving (decision D9) -----------------------------------

    def test_open_and_save_writes_renders_and_keeps_the_archive(self):
        """The archive opens as kind "archive"; a save goes to _renders/."""
        self.assertEqual(self._open(self.archive), 1)
        key = str(self.archive)
        self.assertEqual(self.page.get_current_path(), key)
        target = self.page._docs[key]["target"]
        self.assertEqual(target.kind, "archive")
        self.assertEqual(target.label, "roll_01 (raw archive)")
        self.assertEqual(target.image_path, str(self.archive / "scan.tiff"))
        self.assertEqual(target.note, OPENED_NOTE)

        self.page._panel.set_recipe(self._recipe(LEVELS))
        self.page._on_edit_timer()
        result = self.page.save_current(run_sync=True)
        self.assertTrue(result["ok"], result["message"])
        renders = self.tmp / "roll_01_renders"
        render = renders / "scan_edited.tiff"
        self.assertEqual(result["render"], str(render))
        self.assertTrue(render.is_file())
        self.assertEqual(Path(result["sidecar"]), recipes.sidecar_path(render))
        self.assertTrue(recipes.sidecar_path(render).is_file())
        self.assertFalse((self.archive / "scan_edited.tiff").exists())

        # Decision D9: every file inside the archive is byte-identical.
        self.assertEqual(snapshot_tree(self.archive), self.archive_bytes)

    def test_saving_twice_never_overwrites_a_render(self):
        """A second save gets <stem>_edited-2.tiff; the first is kept."""
        self.assertEqual(self._open(self.archive), 1)
        first = self.page.save_current(run_sync=True)
        self.assertTrue(first["ok"], first["message"])
        first_bytes = Path(first["render"]).read_bytes()
        second = self.page.save_current(run_sync=True)
        self.assertTrue(second["ok"], second["message"])
        self.assertEqual(
            second["render"], str(self.tmp / "roll_01_renders" / "scan_edited-2.tiff")
        )
        self.assertEqual(Path(first["render"]).read_bytes(), first_bytes)
        self.assertEqual(snapshot_tree(self.archive), self.archive_bytes)

    # --- checksum failure (decision D11) ----------------------------------

    def test_corrupted_archive_shows_the_checksum_banner_and_opens_nothing(self):
        """The opener's own banner (issue #255) and None — never a ValueError."""
        capture = self.archive / "scan.tiff"
        before = hashlib.sha256(capture.read_bytes()).hexdigest()
        data = bytearray(capture.read_bytes())
        data[len(data) // 2] ^= 0x01
        capture.write_bytes(bytes(data))
        after = hashlib.sha256(capture.read_bytes()).hexdigest()
        # The flip is this test's own setup; from here on the opener
        # must not write anything either.
        self.archive_bytes = snapshot_tree(self.archive)

        self.assertEqual(self._open(self.archive), 0)
        self.assertIsNone(self.page.get_current_path())
        # Issue #255: the opener's error is a banner with the next step.
        self.assertEqual(
            harness.banner_texts(self.page),
            [
                "Archive roll_01 failed its checksum check: "
                f"Checksum mismatch: scan.tiff (expected {before}, got {after}). "
                + CHECKSUM_FAILED_NEXT_STEP
            ],
        )
        self.assertNotIn("Could not open", harness.banner_texts(self.page)[0])
        self.assertEqual(snapshot_tree(self.archive), self.archive_bytes)

    # --- what the opener claims -------------------------------------------

    def test_manifest_file_opens_and_plain_exports_are_not_claimed(self):
        """export_manifest.json opens its archive; other manifests do not."""
        manifest = self.archive / "export_manifest.json"
        self.assertEqual(self._open(manifest), 1)
        target = self.page._docs[str(manifest)]["target"]
        self.assertEqual(target.kind, "archive")
        self.assertEqual(target.image_path, str(self.archive / "scan.tiff"))
        self.assertEqual(target.note, OPENED_NOTE)

        plain = self.tmp / "plain_export"
        plain.mkdir()
        (plain / "export_manifest.json").write_text(
            '{"note": "an ordinary export"}\n', encoding="utf-8"
        )
        self.assertEqual(self._open(plain), 0)
        self.assertEqual(self._open(plain / "export_manifest.json"), 0)


class ExportPageRawArchiveTests(_GuiMixin, unittest.TestCase):
    """The Export pane's ``Raw archive`` switch (issue #112)."""

    def setUp(self):
        from PIL import Image

        from studio.ui.export_page import ExportPage

        self.tmp = make_scratch_dir()
        self.scan = self.tmp / "scan.tiff"
        Image.new("RGB", (16, 12), (120, 90, 60)).save(self.scan, format="TIFF")
        self.page = ExportPage(settings=None)
        self.page._output_dir = str(self.tmp / "out")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_switch_path_archives_without_a_positive(self):
        """On: no positive is required and export_raw_archive runs (stubbed)."""
        self.page.set_export_data(str(self.scan), None, None)
        self.assertFalse(self.page._export_button.get_sensitive())
        self.page._raw_archive_row.set_active(True)
        self.assertTrue(self.page._export_button.get_sensitive())

        calls = []
        scheduled = []

        def stub(original_path, output_dir):
            calls.append((original_path, output_dir))
            return {
                "ok": True,
                "archive_dir": output_dir,
                "manifest_path": os.path.join(output_dir, "export_manifest.json"),
                "capture_path": None,
                "recipe_path": None,
                "render_fingerprint": None,
                "errors": [],
                "message": "",
            }

        with mock.patch("studio.export.export_raw_archive", side_effect=stub), \
                mock.patch(
                    "studio.ui.export_page.threading",
                    types.SimpleNamespace(Thread=_InlineThread),
                ), mock.patch(
                    "studio.ui.export_page.GLib.idle_add",
                    side_effect=lambda fn, *args: scheduled.append((fn, args)),
                ):
            self.page._on_export(None)

        self.assertEqual(len(calls), 1)
        original_path, archive_dir = calls[0]
        self.assertEqual(original_path, str(self.scan))
        self.assertEqual(os.path.dirname(archive_dir), str(self.tmp / "out"))
        self.assertTrue(os.path.basename(archive_dir).startswith("lumenosity_"))
        self.assertEqual(len(scheduled), 1)
        done, args = scheduled[0]
        done(*args)
        # The archive is reported without a positive.
        self.assertEqual(
            self.page._status_label.get_text(),
            f"Export complete: {archive_dir}\n"
            f"Manifest: {os.path.join(archive_dir, 'export_manifest.json')}",
        )

        self.page._raw_archive_row.set_active(False)
        self.assertFalse(self.page._export_button.get_sensitive())

    def test_completion_names_the_capture_actually_archived(self):
        """#195 review: the status names the archived capture, not the file shown.

        The Export pane shows ``scan_adjusted.tiff``; the raw archive
        holds the capture ``scan.tiff``. The completion status says so.
        """
        from PIL import Image

        from studio.jobs import apply_exposure_adjustments, write_adjusted_outputs

        exposure = {"levels": (10, 1.2, 240)}
        adjusted = self.tmp / "scan_adjusted.tiff"
        with Image.open(self.scan) as im:
            im.load()
            image, steps = apply_exposure_adjustments(im, exposure)
        write_adjusted_outputs(exposure, str(self.scan), image, str(adjusted), steps)
        archive_dir = self.tmp / "out" / "densilume_test"
        result = export_raw_archive(str(adjusted), str(archive_dir))
        self.assertTrue(result["ok"], result["message"])
        self.page._exporting = True
        self.page._export_done(result, True)
        self.assertEqual(
            self.page._status_label.get_text(),
            f"Export complete: {archive_dir}\n"
            "Archived capture: scan.tiff\n"
            f"Manifest: {archive_dir / 'export_manifest.json'}",
        )
