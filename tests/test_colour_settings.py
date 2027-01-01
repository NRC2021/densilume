"""Issue #108 — choosing the rendering intent and the working space.

- ``WorkingSpaceTests`` (no display): a new edit records the chosen
  working space, saved settings keep theirs, and a file with its own
  profile or a grey picture isn't given one.
- ``ScanTests`` (no display): a scan's settings record it and its
  ``_adjusted`` file carries the profile, with the same pixels.
- ``ExportWithMetadataTests`` (no display): a converted positive carries
  both its profile and the picture's metadata.
- ``ExportPaneTests``: the pane's rows restore and save the choices, and
  the export converts with them.
- ``PaneTests``: the Edit pane and the Preview window use the setting.

The conversion itself is covered by ``tests/test_icc_convert.py``. No
scanner is touched; the profiles come from ``tests/_icc_fixtures.py``.

Issue: https://github.com/NRC2021/densilume/issues/108

Run from the repo root:

    GTK_A11Y=none python3 -m unittest tests.test_colour_settings -v
"""

import json
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from PIL import Image  # noqa: E402

from studio import edit_io, icc, jobs, presets, raw_archive  # noqa: E402
from studio import recipe as recipes  # noqa: E402
from studio.export import export_scan  # noqa: E402
from studio.settings import Settings  # noqa: E402
from tests import gui_harness  # noqa: E402
from tests.test_icc_convert import (  # noqa: E402
    ADOBE,
    GREY,
    LEVELS,
    SRGB,
    ScratchCase,
    make_ramp,
)

_GTK_PROBE = (
    "import gi; gi.require_version('Gtk','4.0'); gi.require_version('Adw','1'); "
    "from gi.repository import Adw, Gtk; "
    "import sys; sys.exit(0 if Gtk.init_check() else 1)"
)


def _gtk_available():
    probe = subprocess.run(
        [sys.executable, "-c", _GTK_PROBE], capture_output=True, timeout=60
    )
    return probe.returncode == 0


GTK_AVAILABLE = _gtk_available()
EXPOSURE = {"mm": (0.0, 0.0, 10.0, 10.0), "levels": (20, 1.1, 230)}


class SettingsCase(ScratchCase):
    def make_settings(self, **values):
        settings = Settings(path=self.tmp / "settings.json")
        for key, value in values.items():
            settings.set(key, value)
        return settings

    def read_settings(self):
        return json.loads((self.tmp / "settings.json").read_text(encoding="utf-8"))


class WorkingSpaceTests(SettingsCase):
    def get_working(self, path, working_space="adobe_rgb"):
        return edit_io.open_for_edit(path, working_space)[0].colour["working"]

    def test_the_setting_decides_and_srgb_is_the_default(self):
        self.assertEqual(icc.get_working_space(None), "srgb")
        self.assertEqual(icc.get_working_space(self.make_settings()), "srgb")
        settings = self.make_settings(working_space="adobe_rgb")
        self.assertEqual(icc.get_working_space(settings), "adobe_rgb")

    def test_a_space_this_computer_or_version_does_not_have_is_not_used(self):
        self.assertEqual(
            icc.get_working_space(self.make_settings(working_space="prophoto")), "srgb"
        )
        self.use_profiles(self.tmp / "no-profiles-here")
        settings = self.make_settings(working_space="adobe_rgb")
        self.assertEqual(icc.get_working_space(settings), "srgb")
        self.assertEqual(icc.available_working_spaces(), ["srgb"])

    def test_a_new_edit_records_it(self):
        picture = self.save(make_ramp())
        self.assertEqual(self.get_working(picture), "adobe_rgb")
        self.assertEqual(self.get_working(picture, "srgb"), "srgb")

    def test_a_default_edit_is_the_recipe_it_always_was(self):
        picture = self.save(make_ramp())
        self.assertNotIn("colour", edit_io.open_for_edit(picture)[0].to_dict())

    def test_saved_settings_keep_their_own(self):
        picture = self.save(make_ramp())
        recipes.save_sidecar(
            recipes.Recipe(ops=[LEVELS], source=recipes.source_from_file(picture)), picture
        )
        self.assertEqual(self.get_working(picture), "srgb")

    def test_a_file_with_its_own_profile_and_a_grey_one_are_not_given_one(self):
        self.assertEqual(
            self.get_working(self.save(make_ramp(), "own.tiff", icc_profile=SRGB)), "srgb"
        )
        self.assertEqual(self.get_working(self.save(make_ramp("L"), "grey.tiff")), "srgb")
        # A grey profile says nothing about a colour picture's numbers.
        self.assertEqual(
            self.get_working(self.save(make_ramp(), "odd.tiff", icc_profile=GREY)),
            "adobe_rgb",
        )

    def test_a_batch_uses_it_for_files_without_settings(self):
        picture = self.save(make_ramp())
        [result] = edit_io.apply_preset_to_files(
            [picture], [LEVELS], working_space="adobe_rgb"
        )
        self.assertTrue(result["ok"], result["message"])
        self.assertEqual(self.read(result["render"])[1], ADOBE)
        self.assertEqual(recipes.load(result["sidecar"]).colour["working"], "adobe_rgb")


    def test_a_raw_archive_without_settings_uses_it(self):
        scan = self.save(make_ramp(), "scan.tiff")
        archive = self.tmp / "roll_01"
        self.assertTrue(raw_archive.export_raw_archive(str(scan), str(archive))["ok"])
        recipe = raw_archive.open_archive(archive, "adobe_rgb")[1]
        self.assertEqual(recipe.colour["working"], "adobe_rgb")
        self.assertNotIn("colour", raw_archive.open_archive(archive)[1].to_dict())


class ScanTests(SettingsCase):
    def write(self, working_space):
        """The two files a scan writes: ``(recipe, image, profile)``."""
        capture = self.save(make_ramp(), f"scan-{working_space}.tiff")
        before = capture.read_bytes()
        adjusted = self.tmp / f"scan-{working_space}_adjusted.tiff"
        with Image.open(capture) as image:
            picture, steps = jobs.apply_exposure_adjustments(image, EXPOSURE)
        sidecar, error = jobs.write_adjusted_outputs(
            EXPOSURE, str(capture), picture, str(adjusted), steps,
            working_space=working_space,
        )
        self.assertIsNone(error)
        self.assertEqual(capture.read_bytes(), before)
        return recipes.load(sidecar), *self.read(adjusted)

    def test_the_adjusted_file_and_the_settings_say_adobe_rgb(self):
        recipe, image, profile = self.write("adobe_rgb")
        self.assertEqual(recipe.colour["working"], "adobe_rgb")
        self.assertEqual(profile, ADOBE)
        plain_recipe, plain_image, plain_profile = self.write("srgb")
        self.assertNotIn("colour", plain_recipe.to_dict())
        self.assertIsNone(plain_profile)
        self.assertEqual(image.tobytes(), plain_image.tobytes(), "the numbers are the same")

    def test_the_options_of_a_scan_reach_the_files(self):
        def scan(path, *_args, **_kwargs):
            make_ramp().save(path)

        with mock.patch("studio.acquire.scan_frame", side_effect=scan):
            result = jobs.run_exposure(
                EXPOSURE, str(self.tmp), "roll_exposure01", {"working_space": "adobe_rgb"}
            )
        self.assertTrue(result["ok"], result["error"])
        self.assertEqual(self.read(result["adjusted"])[1], ADOBE)

    def test_a_queued_job_keeps_the_space_it_was_queued_with(self):
        def scan(path, *_args, **_kwargs):
            make_ramp().save(path)

        job = jobs.ScanJob(
            name="roll", exposures=[EXPOSURE],
            output={"dir": str(self.tmp), "working_space": "adobe_rgb"},
        )
        with mock.patch("studio.acquire.scan_frame", side_effect=scan):
            [result] = jobs.run_jobs([job])
        self.assertTrue(result["ok"], result["error"])
        self.assertEqual(self.read(result["adjusted"])[1], ADOBE)


class ExportWithMetadataTests(ScratchCase):
    def test_a_converted_positive_carries_its_profile_and_the_metadata(self):
        """#108 and #116 both rewrite the archived positive, in that order."""
        original = self.save(make_ramp(), "scan.tiff")
        positive = self.save(make_ramp(), "positive.tiff")
        result = export_scan(
            original_path=str(original), selected_output_path=str(positive),
            output_dir=str(self.tmp / "archive"), adapter_results=[],
            options={"icc_profile": {"choice": "adobe_rgb"}}, icc_profile_bytes=ADOBE,
            metadata={"title": "Harbour"}, convert_intent="relative_bpc",
        )
        self.assertTrue(result["success"], result["errors"])
        image, profile = self.read(result["positive_path"])
        self.assertEqual(profile, ADOBE)
        self.assertEqual(
            image.tobytes(),
            icc.convert_image(make_ramp(), SRGB, ADOBE, "relative_bpc").tobytes(),
        )
        manifest = json.loads(Path(result["manifest_path"]).read_text())
        self.assertTrue(manifest["metadata"]["embedded"]["embedded"], manifest["metadata"])
        self.assertTrue(manifest["selected_positive"]["icc_profile"]["converted"])


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 or a display unavailable")
class PaneCase(SettingsCase):
    @classmethod
    def setUpClass(cls):
        import gi

        gi.require_version("Gtk", "4.0")
        gi.require_version("Adw", "1")
        from gi.repository import Adw

        Adw.init()

    def find_row(self, pane, title):
        from gi.repository import Adw

        return next(
            row for row in gui_harness.walk(pane)
            if isinstance(row, Adw.ComboRow) and row.get_title() == title
        )

    def get_labels(self, row):
        model = row.get_model()
        return [model.get_string(index) for index in range(model.get_n_items())]

    def choose(self, row, label):
        row.set_selected(self.get_labels(row).index(label))


class ExportPaneTests(PaneCase):
    def make_pane(self, settings=None):
        from studio.ui.export_page import ExportPage

        return ExportPage(settings=settings or self.make_settings())

    def test_the_rows_offer_the_choices_and_start_at_the_defaults(self):
        pane = self.make_pane()
        intent = self.find_row(pane, "Rendering intent")
        self.assertEqual(
            self.get_labels(intent),
            [
                "Perceptual",
                "Relative colorimetric + black-point compensation",
                "Saturation",
                "Absolute colorimetric",
            ],
        )
        self.assertEqual(self.get_labels(intent)[intent.get_selected()][:8], "Relative")
        working = self.find_row(pane, "Working space")
        self.assertEqual(self.get_labels(working), ["sRGB", "Adobe RGB (1998)"])
        self.assertEqual(working.get_selected(), 0)
        self.assertIn("sRGB", self.get_labels(self.find_row(pane, "Output profile")))

    def test_the_choices_are_remembered(self):
        pane = self.make_pane()
        self.choose(self.find_row(pane, "Rendering intent"), "Saturation")
        self.choose(self.find_row(pane, "Working space"), "Adobe RGB (1998)")
        saved = self.read_settings()
        self.assertEqual(
            (saved["export_intent"], saved["working_space"]), ("saturation", "adobe_rgb")
        )
        again = self.make_pane(Settings(path=self.tmp / "settings.json"))
        self.assertEqual(self.find_row(again, "Rendering intent").get_selected(), 2)
        self.assertEqual(self.find_row(again, "Working space").get_selected(), 1)

    def test_unusable_saved_choices_fall_back_to_the_defaults(self):
        pane = self.make_pane(
            self.make_settings(export_intent="nonsense", working_space="prophoto")
        )
        self.assertEqual(self.find_row(pane, "Rendering intent").get_selected(), 1)
        self.assertEqual(self.find_row(pane, "Working space").get_selected(), 0)

    def test_an_export_converts_with_the_chosen_profile_and_intent(self):
        original = self.save(make_ramp(), "scan.tiff")
        positive = self.save(make_ramp(), "positive.tiff")
        folder = self.tmp / "exports"
        folder.mkdir()
        pane = self.make_pane(
            self.make_settings(
                export_profile="adobe_rgb", export_intent="saturation",
                contact_sheet=False, last_output_dir=str(folder),
            )
        )
        pane.set_export_data(str(original), str(positive), {})
        gui_harness.find_labelled(pane, "button", "Export Archive", reachable=None).emit(
            "clicked"
        )
        self.assertTrue(
            gui_harness.wait_until(lambda: list(folder.glob("*/export_manifest.json")))
        )
        gui_harness.wait_idle()
        [manifest] = folder.glob("*/export_manifest.json")
        entry = json.loads(manifest.read_text())["selected_positive"]
        self.assertEqual(entry["icc_profile"]["intent"], "saturation")
        self.assertTrue(entry["icc_profile"]["converted"])
        self.assertEqual(self.read(manifest.parent / "positive.tiff")[1], ADOBE)


class PaneTests(PaneCase):
    def test_the_edit_pane_starts_a_new_edit_in_the_working_space(self):
        from studio.ui.edit_page import EditPage

        gui_harness.finish_work_before_cleanup(self, debounce=True)
        page = EditPage(
            settings=self.make_settings(working_space="adobe_rgb"),
            presets_dir=self.tmp / "presets",
        )
        page.open_files([str(self.save(make_ramp()))])
        result = page.save_current(run_sync=True)
        self.assertTrue(result["ok"], result["message"])
        self.assertEqual(self.read(result["render"])[1], ADOBE)

    def test_the_queues_apply_preset_uses_it(self):
        from tests import file_dialog_support

        from studio.ui.queue_page import QueuePage

        folder = self.tmp / "presets"
        presets.save_preset(folder, "Warm", [LEVELS])
        picture = self.save(make_ramp(), "a.tiff")
        with mock.patch.object(presets, "default_presets_dir", return_value=folder):
            queue = QueuePage(settings=self.make_settings(working_space="adobe_rgb"))
            gui_harness.find_labelled(
                queue, "toggle-button", "Apply Preset", reachable=None
            ).set_active(True)
            with file_dialog_support.fake_file_dialogs() as dialogs:
                gui_harness.click(gui_harness.find(queue, "button", "Add Files…"))
            dialogs.last.choose(picture)
            [result] = queue.apply_preset("Warm", run_sync=True)
        self.assertTrue(result["ok"], result["message"])
        self.assertEqual(self.read(result["render"])[1], ADOBE)

    def open_preview_window(self, **settings):
        """A Preview window with one ticked exposure, and its scanned files."""
        from studio.ui.preview_canvas import PreviewCanvas
        from studio.ui.preview_window import PreviewWindow

        routed = []
        window = PreviewWindow(
            settings=self.make_settings(**settings), on_scan_completed=routed.append
        )
        self.addCleanup(window.destroy)
        gui_harness.finish_work_before_cleanup(self, debounce=True)
        window.set_scan_config(
            {
                "resolution": 400, "source": "Flatbed", "film_type": None,
                "depth_id": "8", "output_path": str(self.tmp / "roll.tiff"),
                "batch_name": "",
            }
        )
        canvas = gui_harness.find_instance(window, PreviewCanvas)
        canvas.set_preview(None, (600, 300), (200.0, 300.0))
        index = canvas.add_exposure_px((60, 30, 300, 200))
        canvas.exposures[index].update(levels=(20, 1.1, 230))
        return window, canvas.exposures[index], routed

    def scan(self, window, routed):
        def fake_scan(path, *_args, **_kwargs):
            make_ramp(size=(800, 400)).save(path, dpi=(400, 400))
            return {"exit_code": 0, "output_path": str(path)}

        button = gui_harness.find_labelled(
            window, "button", "Scan Selected Exposures…", reachable=None
        )
        with mock.patch("studio.acquire.scan_frame", side_effect=fake_scan):
            button.emit("clicked")
            self.assertTrue(gui_harness.wait_until(lambda: routed), "the scan never ended")

    def test_scans_from_the_preview_window_use_it(self):
        window, _exposure, routed = self.open_preview_window(working_space="adobe_rgb")
        self.scan(window, routed)
        [adjusted] = self.tmp.glob("*_adjusted.tiff")
        self.assertEqual(self.read(adjusted)[1], ADOBE)

    def test_a_scan_split_into_exposures_uses_it_too(self):
        window, _exposure, routed = self.open_preview_window(working_space="adobe_rgb")
        gui_harness.toggle(
            next(
                widget for widget in gui_harness.walk(window)
                if hasattr(widget, "get_label") and hasattr(widget, "set_active")
                and str(widget.get_label()).startswith("Scan once")
            ),
            True,
        )
        self.scan(window, routed)
        [adjusted] = self.tmp.glob("*_adjusted.tiff")
        self.assertEqual(self.read(adjusted)[1], ADOBE)

    def test_a_job_added_from_the_preview_window_carries_it(self):
        window, _exposure, _routed = self.open_preview_window(working_space="adobe_rgb")
        added = []
        from gi.repository import Gtk

        class MainWindow(Gtk.Window):
            def add_scan_job(self, job):
                added.append(job)

        main = MainWindow()
        self.addCleanup(main.destroy)
        window.set_transient_for(main)
        gui_harness.find_labelled(
            window, "button", "Add to Scan Jobs", reachable=None
        ).emit("clicked")
        self.assertEqual([job.output["working_space"] for job in added], ["adobe_rgb"])

    def test_saving_settings_to_a_capture_keeps_the_space_it_had(self):
        for saved, setting, expected in (
            (None, "adobe_rgb", "adobe_rgb"),
            ("srgb", "adobe_rgb", "srgb"),
            ("adobe_rgb", "srgb", "adobe_rgb"),
        ):
            with self.subTest(saved=saved, setting=setting):
                capture = self.save(make_ramp(), f"capture-{saved}.tiff")
                if saved:
                    recipes.save_sidecar(
                        recipes.Recipe(
                            ops=[LEVELS], source=recipes.source_from_file(capture),
                            colour={"working": saved},
                        ),
                        capture,
                    )
                window, exposure, _routed = self.open_preview_window(
                    working_space=setting
                )
                exposure["capture_path"] = str(capture)
                gui_harness.find_labelled(
                    window, "button", "Save Settings to Capture", reachable=None
                ).emit("clicked")
                loaded = recipes.load(recipes.sidecar_path(capture))
                self.assertEqual(loaded.colour["working"], expected)


if __name__ == "__main__":
    unittest.main()
