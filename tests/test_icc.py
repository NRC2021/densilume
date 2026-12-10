"""Issue #4 — ICC profile management on the Export pane.

Two layers, like tests/test_settings.py:

1. ``IccProfileTests`` — headless: profile resolution (built-in sRGB,
   file-backed named profiles, custom files, honest unavailability),
   profile embedding into TIFF/JPEG, and the export_scan integration
   (profile embedded into the archived positive, recorded in the
   manifest, hashes consistent, archived original untouched).

2. ``ExportProfileGuiTests`` — display-gated: the Export pane combo
   restores/persists the profile choice and the custom profile file
   across a "restart", using the same fake-dialog pattern as the
   tests for issues #3 and #14.

No scanner is touched (the 16-bit note is a static string), no
converter tool runs, and search dirs are patched to throwaway
locations so nothing depends on this machine's profile inventory —
except the built-in sRGB fallback, which is the point.

Issue: https://github.com/NRC2021/densilume/issues/4

Run from the repo root:

    python3 -m unittest discover -s tests -v
"""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from PIL import Image  # noqa: E402

from studio import icc  # noqa: E402
from studio.adapters.base import sha256_file  # noqa: E402
from studio.export import export_scan  # noqa: E402
from studio.icc import (  # noqa: E402
    CUSTOM_CHOICE,
    NAMED_PROFILES,
    available_choices,
    builtin_srgb_bytes,
    embed_icc_profile,
    find_profile_file,
    get_profile,
)
from studio.settings import Settings  # noqa: E402

_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None


def make_scratch_dir() -> Path:
    return Path(tempfile.mkdtemp(prefix="pn-icc-tests-", dir=_SCRATCH_BASE)).resolve()


class IccProfileTests(unittest.TestCase):
    """Profile resolution and embedding — no GTK, no display."""

    def setUp(self):
        self.tmp = make_scratch_dir()
        self.empty_dirs = [self.tmp / "nowhere"]

    def tearDown(self):
        import shutil

        shutil.rmtree(self.tmp, ignore_errors=True)

    # ------------------------------------------------------------- fixtures

    def make_tiff(self, name="scan.tiff", size=(8, 6)):
        path = self.tmp / name
        Image.new("RGB", size, (10, 20, 30)).save(path, format="TIFF")
        return path

    def patch_dirs(self, dirs):
        return mock.patch.object(icc, "profile_search_dirs", return_value=dirs)

    # ------------------------------------------------------------- resolution

    def test_builtin_srgb_is_valid(self):
        """The LittleCMS-synthesized sRGB profile parses and is non-empty."""
        data = builtin_srgb_bytes()
        self.assertIsInstance(data, bytes)
        self.assertGreater(len(data), 100)
        self.assertTrue(icc._validate_profile_bytes(data).lower().startswith("srgb"))

    def test_srgb_available_even_with_no_files(self):
        """sRGB always resolves — built-in fallback when no file exists."""
        with self.patch_dirs(self.empty_dirs):
            profile = get_profile("srgb")
        self.assertTrue(profile["available"])
        self.assertIsNotNone(profile["bytes"])
        self.assertIn("built-in", profile["source"])

    def test_named_profile_found_in_search_dirs(self):
        """A named profile resolves from the first matching file."""
        library = self.tmp / "icc-library"
        library.mkdir()
        fake = library / "ProPhoto-RGB.icc"
        fake.write_bytes(builtin_srgb_bytes())  # valid ICC bytes stand in

        with self.patch_dirs([library]):
            found = find_profile_file("prophoto")
            self.assertEqual(found, fake)
            profile = get_profile("prophoto")

        self.assertTrue(profile["available"])
        self.assertEqual(profile["source"], str(fake))
        self.assertEqual(profile["bytes"], fake.read_bytes())
        self.assertEqual(profile["label"], NAMED_PROFILES["prophoto"]["label"])

    def test_named_profile_missing_is_honest(self):
        """Missing Adobe RGB files -> unavailable, no bytes, clear error."""
        with self.patch_dirs(self.empty_dirs):
            profile = get_profile("adobe_rgb")
        self.assertFalse(profile["available"])
        self.assertIsNone(profile["bytes"])
        self.assertIn("no profile file found", profile["error"])
        self.assertIn("compatibleWithAdobeRGB1998.icc", profile["error"])

    def test_available_choices_follow_the_filesystem(self):
        """sRGB + custom always; others only when their file exists."""
        with self.patch_dirs(self.empty_dirs):
            self.assertEqual(available_choices(), ["srgb", CUSTOM_CHOICE])

        library = self.tmp / "icc-library-2"
        library.mkdir()
        (library / "ProPhoto-RGB.icc").write_bytes(builtin_srgb_bytes())
        with self.patch_dirs([library]):
            self.assertEqual(
                available_choices(), ["srgb", "prophoto", CUSTOM_CHOICE]
            )

    def test_user_dir_beats_system_dir(self):
        """The user-local override directory is searched first."""
        user_dir = self.tmp / "user-icc"
        user_dir.mkdir()
        system_dir = self.tmp / "system-icc"
        system_dir.mkdir()
        (system_dir / "ProPhoto-RGB.icc").write_bytes(builtin_srgb_bytes())
        (user_dir / "ProPhoto-RGB.icc").write_bytes(builtin_srgb_bytes())

        with self.patch_dirs([user_dir, system_dir]):
            self.assertEqual(find_profile_file("prophoto"), user_dir / "ProPhoto-RGB.icc")

    def test_custom_profile(self):
        """A custom .icc file resolves; garbage is rejected honestly."""
        good = self.tmp / "my-profile.icc"
        good.write_bytes(builtin_srgb_bytes())
        profile = get_profile(CUSTOM_CHOICE, custom_path=str(good))
        self.assertTrue(profile["available"])
        self.assertEqual(profile["bytes"], good.read_bytes())
        self.assertEqual(profile["source"], str(good))

        bad = self.tmp / "garbage.icc"
        bad.write_bytes(b"definitely not an icc profile")
        profile = get_profile(CUSTOM_CHOICE, custom_path=str(bad))
        self.assertFalse(profile["available"])
        self.assertIsNone(profile["bytes"])
        self.assertIn("not a valid ICC profile", profile["error"])

        missing = get_profile(CUSTOM_CHOICE, custom_path=str(self.tmp / "nope.icc"))
        self.assertFalse(missing["available"])

    def test_unknown_choice_is_rejected(self):
        profile = get_profile("hdr_hyper_gamma")
        self.assertFalse(profile["available"])
        self.assertIn("unknown profile choice", profile["error"])

    # ------------------------------------------------------------- embedding

    def test_embed_into_tiff(self):
        """Acceptance: an exported TIFF carries the embedded profile."""
        tiff = self.make_tiff()
        data = builtin_srgb_bytes()
        result = embed_icc_profile(str(tiff), data)
        self.assertTrue(result["success"], result["error"])

        with Image.open(str(tiff)) as im:
            self.assertEqual(im.format, "TIFF")
            self.assertEqual(im.mode, "RGB")
            self.assertEqual(list(im.size), [8, 6])
            self.assertEqual(im.info.get("icc_profile"), data)

    def test_embed_into_jpeg(self):
        """JPEG positives can carry the profile too."""
        jpeg = self.tmp / "positive.jpg"
        Image.new("RGB", (8, 6), (5, 5, 5)).save(jpeg, format="JPEG", quality=95)
        data = builtin_srgb_bytes()
        result = embed_icc_profile(str(jpeg), data)
        self.assertTrue(result["success"], result["error"])
        with Image.open(str(jpeg)) as im:
            self.assertEqual(im.format, "JPEG")
            self.assertEqual(im.info.get("icc_profile"), data)

    def test_embed_leaves_no_temp_file(self):
        tiff = self.make_tiff()
        embed_icc_profile(str(tiff), builtin_srgb_bytes())
        leftovers = [p.name for p in self.tmp.iterdir() if "tmp-icc" in p.name]
        self.assertEqual(leftovers, [])

    def test_embed_invalid_image_is_graceful(self):
        """Embedding into a non-image reports failure, never raises."""
        blob = self.tmp / "not-an-image.tiff"
        blob.write_bytes(b"not a tiff at all")
        result = embed_icc_profile(str(blob), builtin_srgb_bytes())
        self.assertFalse(result["success"])
        self.assertTrue(result["error"])

    # -------------------------------------------------- export_scan integration

    def export_fixture(self):
        """A tiny original scan + positive pair for export_scan."""
        original = self.make_tiff("original.tiff")
        positive = self.make_tiff("positive.tif")
        return original, positive

    def test_export_scan_embeds_and_records_profile(self):
        """Profile lands in the archived positive and in the manifest."""
        original, positive = self.export_fixture()
        out_dir = self.tmp / "archive"
        data = builtin_srgb_bytes()
        entry = {
            "choice": "srgb",
            "label": "sRGB",
            "description": "sRGB built-in",
            "source": "built-in sRGB (Pillow/LittleCMS)",
            "available": True,
        }

        result = export_scan(
            original_path=str(original),
            selected_output_path=str(positive),
            output_dir=str(out_dir),
            adapter_results=[],
            options={"icc_profile": dict(entry)},
            icc_profile_bytes=data,
        )

        self.assertTrue(result["success"], result["errors"])
        archived_positive = Path(result["positive_path"])

        # The profile is embedded in the archived positive.
        with Image.open(str(archived_positive)) as im:
            self.assertEqual(im.info.get("icc_profile"), data)

        # The manifest records the assignment.
        manifest = json.loads(Path(result["manifest_path"]).read_text())
        recorded = manifest["selected_positive"]["icc_profile"]
        self.assertEqual(recorded["choice"], "srgb")
        self.assertEqual(recorded["label"], "sRGB")
        self.assertTrue(recorded["embedded"])

        # The manifest hash matches the FINAL embedded bytes.
        self.assertEqual(
            manifest["selected_positive"]["sha256"],
            sha256_file(str(archived_positive)),
        )

        # The archived ORIGINAL scan is byte-identical and profile-free.
        archived_original = Path(result["original_path"])
        with Image.open(str(archived_original)) as im:
            self.assertIsNone(im.info.get("icc_profile"))
        self.assertEqual(
            archived_original.read_bytes(),
            original.read_bytes(),
            "the archived original scan must stay byte-identical",
        )

    def test_export_scan_without_bytes_records_not_embedded(self):
        """A profile entry without bytes is recorded honestly."""
        original, positive = self.export_fixture()
        result = export_scan(
            original_path=str(original),
            selected_output_path=str(positive),
            output_dir=str(self.tmp / "archive2"),
            adapter_results=[],
            options={
                "icc_profile": {
                    "choice": "custom",
                    "label": "Custom profile file",
                    "available": False,
                    "error": "custom profile file unreadable",
                }
            },
            icc_profile_bytes=None,
        )
        self.assertTrue(result["success"], result["errors"])
        with Image.open(result["positive_path"]) as im:
            self.assertIsNone(im.info.get("icc_profile"))
        manifest = json.loads(Path(result["manifest_path"]).read_text())
        self.assertFalse(manifest["selected_positive"]["icc_profile"]["embedded"])
        self.assertIn(
            "unreadable", manifest["options"]["icc_profile"]["error"]
        )

    def test_export_scan_still_works_without_any_profile(self):
        """No icc option at all -> unchanged behaviour, no crash."""
        original, positive = self.export_fixture()
        result = export_scan(
            original_path=str(original),
            selected_output_path=str(positive),
            output_dir=str(self.tmp / "archive3"),
            adapter_results=[],
        )
        self.assertTrue(result["success"], result["errors"])
        manifest = json.loads(Path(result["manifest_path"]).read_text())
        self.assertIsNone(manifest["selected_positive"]["icc_profile"])


class ExportProfileGuiTests(unittest.TestCase):
    """Export pane combo + custom profile file across a restart."""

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
            # init_check() can succeed lazily (broadway) while real
            # windows cannot be created — trust a canary instead.
            raise unittest.SkipTest(f"no usable display for GUI wiring tests: {exc}")
        cls.Gtk = Gtk

    def setUp(self):
        self.tmp = make_scratch_dir()
        self.path = self.tmp / "settings.json"

        fake_adapters = lambda: [
            SimpleNamespace(
                name=name,
                description=f"stub {name}",
                is_available=lambda: True,
            )
            for name in ("negpy", "darktable", "negative_vibes", "minilab", "filmscankit")
        ]
        import studio.ui.convert_page as convert_module
        import studio.ui.queue_page as queue_module

        for module in (convert_module, queue_module):
            patcher = mock.patch.object(module, "get_all_adapters", fake_adapters)
            patcher.start()
            self.addCleanup(patcher.stop)

        from studio.ui.window import StudioWindow

        self.StudioWindow = StudioWindow
        self._windows = []

    def tearDown(self):
        for window in self._windows:
            window.destroy()
        import shutil

        shutil.rmtree(self.tmp, ignore_errors=True)

    def make_window(self, settings=None):
        settings = settings if settings is not None else Settings(path=self.path)
        # Issue #176: stub the startup probes, then let the loading
        # overlay close before the panes and shortcuts are used.
        from tests.startup_support import stub_startup_probes, wait_for_startup

        stub_startup_probes(self)
        window = self.StudioWindow(settings=settings)
        self._windows.append(window)
        self.assertTrue(wait_for_startup(window), "startup never finished")
        return window

    def on_disk(self):
        return json.loads(self.path.read_text())

    def test_combo_defaults_to_srgb_and_lists_choices(self):
        window = self.make_window()
        export = window._pages["export"]
        self.assertEqual(export._profile_ids[0], "srgb")
        self.assertIn("custom", export._profile_ids)
        self.assertEqual(export._selected_profile_id(), "srgb")

    def test_profile_choice_survives_a_restart(self):
        first = self.make_window()
        export = first._pages["export"]
        # Pick the custom entry (always present, last in the list).
        export._profile_row.set_selected(len(export._profile_ids) - 1)
        self.assertEqual(self.on_disk()["export_profile"], "custom")

        second = self.make_window()  # fresh window, same settings file
        export2 = second._pages["export"]
        self.assertEqual(export2._selected_profile_id(), "custom")

    def test_custom_profile_file_survives_a_restart(self):
        profile_file = self.tmp / "my-rgb.icc"
        profile_file.write_bytes(builtin_srgb_bytes())

        first = self.make_window()
        export = first._pages["export"]
        fake = SimpleNamespace(
            get_file=lambda: SimpleNamespace(get_path=lambda: str(profile_file)),
            destroy=lambda: None,
        )
        export._on_custom_profile_chosen(fake, self.Gtk.ResponseType.ACCEPT)

        self.assertEqual(export._custom_path, str(profile_file))
        self.assertEqual(self.on_disk()["custom_profile_path"], str(profile_file))

        second = self.make_window()
        export2 = second._pages["export"]
        self.assertEqual(export2._custom_path, str(profile_file))
        self.assertIn("my-rgb.icc", export2._custom_row.get_subtitle())


if __name__ == "__main__":
    unittest.main()
