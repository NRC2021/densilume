"""Issue #284 — Export says when it leaves the ICC profile out of a positive.

Since #205 Export embeds a profile only when the positive can take it
without changing (an 8-bit TIFF whose colour space matches the profile);
any other positive is archived byte-identical and the manifest records
``embed_skip_reason``. This issue makes the Export page say so: the
completion status names the profile left out and the reason, the toast
says ``Export complete — no ICC profile embedded``, and the Color Profile
group says when no profile is embedded. The manifest is unchanged.

- ``ExportResultTests`` (headless): ``export_scan`` returns the manifest's
  reason as ``icc_skip_reason``; the manifest's ICC entry keeps its keys.
- ``ExportPageTests`` (GUI, skipped without a display): the completion
  message for a 16-bit, a JPEG and a greyscale positive, and the 8-bit
  RGB TIFF that still embeds and reports plain ``Export complete``.

No scanner and no installed converter is touched; originals are
byte-compared before and after.

Issue: https://github.com/NRC2021/densilume/issues/284

Run from the repo root:

    python3 -m unittest tests.test_export_icc_skip -v
"""

import json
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

from PIL import Image  # noqa: E402

from studio import icc  # noqa: E402
from studio.export import export_scan  # noqa: E402

_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None

#: The ICC entry keys the manifest held before this issue (#205).
SKIPPED_ENTRY_KEYS = {
    "choice", "label", "description", "source", "available",
    "embedded", "embed_skip_reason",
}
EMBEDDED_ENTRY_KEYS = {"choice", "label", "description", "source", "available", "embedded"}


def _positives(tmp):
    """The four positives: 16-bit, JPEG and greyscale are skipped; 8-bit RGB embeds."""
    paths = {
        "16-bit": tmp / "pos16.tiff",
        "jpeg": tmp / "pos.jpg",
        "grey": tmp / "grey.tiff",
        "rgb8": tmp / "rgb8.tiff",
    }
    Image.new("I;16", (24, 16), 30000).save(paths["16-bit"], format="TIFF")
    Image.new("RGB", (24, 16), (120, 90, 60)).save(paths["jpeg"], format="JPEG")
    Image.new("L", (24, 16), 100).save(paths["grey"], format="TIFF")
    Image.new("RGB", (24, 16), (120, 90, 60)).save(paths["rgb8"], format="TIFF")
    return paths


def _srgb():
    profile = icc.get_profile("srgb")
    entry = {key: profile[key] for key in ("choice", "label", "description", "source", "available")}
    return profile, entry


class _Scratch:
    def make_scratch(self):
        tmp = Path(tempfile.mkdtemp(prefix="pn-export-icc-", dir=_SCRATCH_BASE)).resolve()
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        self.scan = tmp / "scan.tiff"
        Image.new("RGB", (24, 16), (200, 150, 100)).save(self.scan, format="TIFF")
        self.positives = _positives(tmp)
        self.before = {p: p.read_bytes() for p in [self.scan, *self.positives.values()]}
        self.addCleanup(self.assert_originals_untouched)
        return tmp

    def assert_originals_untouched(self):
        for path, data in self.before.items():
            self.assertEqual(path.read_bytes(), data, f"{path.name} was modified")


class ExportResultTests(_Scratch, unittest.TestCase):
    """``export_scan`` hands the page the reason the manifest records."""

    def setUp(self):
        self.tmp = self.make_scratch()
        self.profile, self.entry = _srgb()

    def export(self, kind):
        out = self.tmp / f"archive-{kind}"
        result = export_scan(
            original_path=str(self.scan),
            selected_output_path=str(self.positives[kind]),
            output_dir=str(out),
            options={"jpeg_quality": 95, "icc_profile": dict(self.entry)},
            icc_profile_bytes=self.profile["bytes"],
        )
        self.assertTrue(result["success"], result["errors"])
        manifest = json.loads(Path(result["manifest_path"]).read_text())
        return result, manifest["selected_positive"]["icc_profile"]

    def test_a_skipped_profile_comes_back_with_its_reason(self):
        for kind, word in (("16-bit", "16 bits"), ("jpeg", "JPEG"), ("grey", "greyscale")):
            with self.subTest(kind=kind):
                result, entry = self.export(kind)
                self.assertIn(word, result["icc_skip_reason"])
                self.assertEqual(result["icc_skip_reason"], entry["embed_skip_reason"])
                self.assertFalse(entry["embedded"])
                self.assertEqual(set(entry), SKIPPED_ENTRY_KEYS)

    def test_an_embedded_profile_has_no_reason(self):
        result, entry = self.export("rgb8")
        self.assertIsNone(result["icc_skip_reason"])
        self.assertTrue(entry["embedded"])
        self.assertEqual(set(entry), EMBEDDED_ENTRY_KEYS)


class _InlineThread:
    """A worker that runs its target inline (no main loop needed)."""

    def __init__(self, target=None, **_kwargs):
        self._target = target

    def start(self):
        self._target()


class ExportPageTests(_Scratch, unittest.TestCase):
    """The Export page names the profile it left out, and why."""

    @classmethod
    def setUpClass(cls):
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
            Gtk.Window()
        except RuntimeError as exc:
            raise unittest.SkipTest(f"display unusable: {exc}")

    def setUp(self):
        from studio.ui import export_page

        self.export_page = export_page
        self.tmp = self.make_scratch()
        self.page = export_page.ExportPage()
        self.page._output_dir = str(self.tmp / "out")
        self.page._contact_sheet_check.set_active(False)
        self.page._profile_row.set_selected(self.page._profile_ids.index("srgb"))
        self.toasts = []

    def export(self, kind):
        self.page.set_export_data(str(self.scan), str(self.positives[kind]), {})
        def call_now(fn, *args):
            """Run the idle callback inline and return a source id.

            Patching PyGObject's ``GLib.idle_add`` with a MagicMock fires
            its side_effect spuriously (mock's own introspection calls it),
            so recording and asserting the call count is flaky. A plain
            function via ``new=`` runs ``_export_done`` exactly when the
            export does, with no such spurious calls.
            """
            fn(*args)
            return 0

        with mock.patch.object(
            self.export_page, "threading", types.SimpleNamespace(Thread=_InlineThread)
        ), mock.patch.object(
            self.export_page.GLib, "idle_add", new=call_now
        ), mock.patch.object(
            self.export_page, "_notify", side_effect=lambda _w, title: self.toasts.append(title)
        ):
            self.page._on_export(None)
        return self.page._status_label.get_text()

    def test_a_16_bit_positive_names_the_skipped_profile_and_why(self):
        status = self.export("16-bit")
        label = icc.get_profile("srgb")["label"]
        self.assertIn(f"{label} was not embedded. ", status)
        self.assertIn("16 bits per channel", status)
        self.assertEqual(self.toasts, ["Export complete — no ICC profile embedded"])

    def test_a_jpeg_and_a_greyscale_positive_say_so_too(self):
        for kind, word in (("jpeg", "JPEG"), ("grey", "greyscale")):
            with self.subTest(kind=kind):
                self.toasts.clear()
                status = self.export(kind)
                self.assertIn("sRGB was not embedded. ", status)
                self.assertIn(word, status)
                self.assertEqual(self.toasts, ["Export complete — no ICC profile embedded"])

    def test_an_8_bit_rgb_tiff_still_embeds_and_reports_as_before(self):
        status = self.export("rgb8")
        self.assertTrue(status.startswith("Export complete: "))
        self.assertNotIn("No ICC profile embedded", status)
        self.assertEqual(self.toasts, ["Export complete"])

    def test_the_profile_group_says_when_none_is_embedded(self):
        description = self.export_page.PROFILE_GROUP_DESCRIPTION
        self.assertIn("8-bit TIFF", description)
        self.assertIn("archived without it", description)
        self.assertEqual(
            self.page._profile_row.get_tooltip_text(), self.export_page.PROFILE_ROW_TOOLTIP
        )

    def test_the_manual_quotes_the_new_strings(self):
        manual = " ".join((REPO_ROOT / "docs" / "USER_MANUAL.md").read_text().split())
        ep = self.export_page
        for text in (
            ep.PROFILE_GROUP_DESCRIPTION,
            ep.PROFILE_ROW_TOOLTIP,
            ep.PROFILE_SKIPPED_TEXT.replace("{label}", "<profile>").replace("{reason}", "<reason>"),
            ep.EXPORT_COMPLETE_NO_PROFILE_TOAST,
        ):
            with self.subTest(text=text):
                self.assertIn(" ".join(text.split()), manual)


if __name__ == "__main__":
    unittest.main()
