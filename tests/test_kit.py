"""Issue #255 — the UI kit: shared controls for feedback and plain text.

``studio/ui/kit.py`` holds the one copy of every feedback control the
panes use; these tests pin each control on its own:

1. ``ProgressWordingTests`` (no display) — the one sentence, "N of M
   ‹things› ‹verb›", while running, when done and when stopped, in
   River's words of 2026-12-25; and an error banner always has a next
   step.
2. ``KitControlTests`` (GUI, skipped without a display) — plain-text
   rows, toasts, error banners and confirmations show a name with
   ``&`` or ``<`` exactly, with markup switched off explicitly; the
   status light's state is part of its accessible name and never shown
   without words; the numeric readout is named with its value; a toast
   reaches the nearest toast host, through transient parents too;
   cancelling a confirmation runs nothing.
3. ``ChooseFilesTests`` (GUI) — ``kit.choose_files`` opens a
   ``Gtk.FileDialog`` (a fake: no real chooser ever opens): its answer
   reaches the caller, a cancel does nothing, a dialog that could not
   open raises a toast, and the starting folder is used only when it
   exists.

Issue: https://github.com/NRC2021/densilume/issues/255

Run from the repo root:

    GTK_A11Y=none python3 -m unittest tests.test_kit -v
"""

import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tests import file_dialog_support  # noqa: E402
from tests import gui_harness as harness  # noqa: E402

_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None

try:
    import gi

    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    from gi.repository import Adw, Gtk  # noqa: F401

    GTK_AVAILABLE = True
except (ImportError, ValueError):  # pragma: no cover - env dependent
    GTK_AVAILABLE = False

#: A name that markup would mangle: "&" breaks Pango, "<1>" would vanish.
TRICKY = "Rolls & Scans <1>"


def require_display(test_class):
    """Skip ``test_class`` where no display can build widgets."""
    from gi.repository import Gtk

    if not Gtk.init_check():
        raise unittest.SkipTest("no display available for GUI tests")
    try:
        Gtk.Window()  # canary: some setups pass init_check but fail here
    except RuntimeError as exc:
        raise unittest.SkipTest(f"display unusable: {exc}")


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class ProgressWordingTests(unittest.TestCase):
    """One sentence for running, done and stopped (River, 2026-12-25)."""

    def setUp(self):
        from studio.ui import kit

        self.kit = kit

    def test_rivers_queue_examples_word_for_word(self):
        files = self.kit.ProgressWording(
            "{done} of {total} files converted",
            "{done} of {total} file converted",
            running_item="file",
        )
        self.assertEqual(files.running(3, 8), "3 of 8 files converted…")
        self.assertEqual(files.finished(8, 8), "Done — 8 of 8 files converted")
        self.assertEqual(
            files.finished(7, 8, failed=1), "Done — 7 of 8 files converted, 1 failed"
        )
        self.assertEqual(
            files.stopped(3, 8),
            "Stopped — 3 of 8 files converted. The file already running finished first.",
        )

    def test_the_counted_things_of_each_pane(self):
        kit = self.kit
        self.assertEqual(
            kit.CONVERTERS_FINISHED.finished(4, 5, failed=1),
            "Done — 4 of 5 converters finished, 1 failed",
        )
        self.assertEqual(
            kit.EXPOSURES_SCANNED.stopped(1, 3),
            "Stopped — 1 of 3 exposures scanned. "
            "The exposure already running finished first.",
        )
        # The Queue counts files but its stop lands between conversions.
        self.assertEqual(
            kit.FILES_CONVERTED.stopped(1, 2),
            "Stopped — 1 of 2 files converted. "
            "The conversion already running finished first.",
        )
        self.assertEqual(kit.FILES_SAVED.running(0, 4), "0 of 4 files saved…")

    def test_notes_follow_the_sentence(self):
        """After a stop they are a sentence of their own (issue #401)."""
        saved = self.kit.FILES_SAVED
        notes = "; 1 archive(s) skipped; 2 settings file(s) kept"
        self.assertEqual(
            saved.add_notes(saved.finished(3, 3), notes),
            "Done — 3 of 3 files saved; 1 archive(s) skipped; 2 settings file(s) kept",
        )
        self.assertEqual(
            saved.add_notes(saved.stopped(1, 3), notes),
            "Stopped — 1 of 3 files saved. The file already running finished first. "
            "1 archive(s) skipped; 2 settings file(s) kept.",
        )
        self.assertEqual(saved.add_notes(saved.stopped(1, 3), ""), saved.stopped(1, 3))

    def test_one_thing_is_singular(self):
        self.assertEqual(
            self.kit.CONVERTERS_FINISHED.finished(1, 1), "Done — 1 of 1 converter finished"
        )

    def test_an_error_banner_always_has_a_next_step(self):
        self.assertEqual(
            self.kit.banner_text("Scan failed: lamp error", "Try again."),
            "Scan failed: lamp error. Try again.",
        )
        self.assertEqual(
            self.kit.banner_text("Export failed!", "Check the folder."),
            "Export failed! Check the folder.",
        )
        for problem, next_step in (("Scan failed", ""), ("", "Try again."), ("x", None)):
            with self.assertRaises(ValueError):
                self.kit.banner_text(problem, next_step)


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class KitControlTests(unittest.TestCase):
    """Each kit control on its own, in an unpresented libadwaita window."""

    @classmethod
    def setUpClass(cls):
        require_display(cls)

    def setUp(self):
        from gi.repository import Adw, Gtk

        from studio.ui import kit

        self.kit = kit
        self.Adw = Adw
        self.Gtk = Gtk
        self.window = Adw.Window()
        self.addCleanup(self.window.destroy)
        self.box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.window.set_content(self.box)

    # --- plain text ------------------------------------------------------

    def test_plain_row_and_status_line_show_names_exactly(self):
        row = self.kit.plain_row(title=TRICKY, subtitle=f"/scans/{TRICKY}.tif")
        line = self.kit.status_line(f"Opened {TRICKY}")
        self.box.append(row)
        self.box.append(line)
        self.assertFalse(row.get_use_markup())
        self.assertFalse(line.get_use_markup())
        texts = harness.visible_texts(self.window)
        self.assertIn(TRICKY, texts)
        self.assertIn(f"/scans/{TRICKY}.tif", texts)
        self.assertIn(f"Opened {TRICKY}", texts)

    # --- toasts ------------------------------------------------------------

    def test_a_toast_is_plain_text(self):
        toast = self.kit.make_toast(f"Opened {TRICKY}")
        self.assertFalse(toast.get_use_markup())
        self.assertEqual(toast.get_title(), f"Opened {TRICKY}")
        self.assertEqual(toast.get_timeout(), self.kit.TOAST_TIMEOUT_SECONDS)

    def test_a_toast_reaches_the_nearest_host(self):
        inner = self.Gtk.Label()
        self.box.append(inner)
        toasts = harness.collect_toasts(self.window)
        self.kit.show_toast(inner, "Scan complete")
        self.assertEqual(toasts, ["Scan complete"])

    def test_a_toast_reaches_the_host_through_a_transient_parent(self):
        """The Preview window's toasts land on the main window."""
        child_window = self.Adw.Window()
        self.addCleanup(child_window.destroy)
        child_window.set_transient_for(self.window)
        label = self.Gtk.Label()
        child_window.set_content(label)
        toasts = harness.collect_toasts(self.window)
        self.kit.show_toast(label, "Test Scan finished")
        self.assertEqual(toasts, ["Test Scan finished"])

    def test_a_toast_without_a_host_is_dropped(self):
        label = self.Gtk.Label()
        self.box.append(label)
        self.kit.show_toast(label, "nobody hears this")  # must not raise

    # --- error banners -------------------------------------------------------

    def test_a_banner_shows_its_text_exactly_until_closed(self):
        banner = self.kit.ErrorBanner()
        self.box.append(banner)
        self.assertEqual(harness.banner_texts(self.window), [])
        self.assertFalse(banner.get_visible(), "a hidden banner takes no room")

        banner.show(f"{TRICKY}.tif could not be opened", "Choose another file.")
        harness.wait_idle()
        self.assertEqual(
            harness.banner_texts(self.window),
            [f"{TRICKY}.tif could not be opened. Choose another file."],
        )
        inner = harness.find_instance(banner, self.Adw.Banner)
        self.assertFalse(inner.get_use_markup())
        self.assertTrue(banner.is_shown())

        harness.close_banner(self.window)
        self.assertEqual(harness.banner_texts(self.window), [])
        self.assertFalse(banner.is_shown())

    def test_a_banner_needs_a_next_step(self):
        banner = self.kit.ErrorBanner()
        with self.assertRaises(ValueError):
            banner.show("Scan failed", "")

    def test_each_action_keeps_its_own_error(self):
        banner = self.kit.ErrorBanner()
        self.box.append(banner)
        banner.show("Scan failed", "Scan again.", action="scan")
        banner.show("Preview failed", "Preview again.", action="preview")
        self.assertEqual(
            harness.banner_texts(self.window), ["Preview failed. Preview again."]
        )
        banner.clear("save")  # an action with no error changes nothing
        banner.clear("preview")
        self.assertEqual(harness.banner_texts(self.window), ["Scan failed. Scan again."])

        banner.show("Preview failed", "Preview again.", action="preview")
        harness.close_banner(self.window)  # the one shown; the other comes back
        self.assertEqual(harness.banner_texts(self.window), ["Scan failed. Scan again."])
        harness.close_banner(self.window)
        self.assertEqual(harness.banner_texts(self.window), [])

    def test_an_error_on_a_page_that_is_sliding_away_raises_a_toast(self):
        stack = self.Gtk.Stack(
            transition_type=self.Gtk.StackTransitionType.SLIDE_LEFT_RIGHT,
            transition_duration=2000,
        )
        banner = self.kit.ErrorBanner(pane="Export")
        page = self.Gtk.Box()
        page.append(banner)
        stack.add_named(page, "export")
        stack.add_named(self.Gtk.Label(label="Scan pane"), "scan")
        self.box.append(stack)
        toasts = harness.collect_toasts(self.window)
        self.window.present()
        self.assertTrue(harness.wait_until(page.get_mapped))
        banner.show("Export failed: disk full.", "Export again.")
        self.assertEqual(toasts, [], "in view, the banner is enough")

        stack.set_visible_child_name("scan")
        banner.show("Export failed: disk full.", "Export again.", announce=False)
        self.assertEqual(toasts, [])
        banner.show("Export failed: disk full.", "Export again.")
        self.assertEqual(toasts, ["Export failed: disk full — see Export"])

    def test_the_toast_names_the_workspace_the_pane_is_in(self):
        """#257: the toast names the pane's workspace or drawer
        (``kit.place_name``), never a pane of the old sidebar."""

        class Place(self.Gtk.Box):
            place_name = "Develop"

        stack = self.Gtk.Stack()
        banner = self.kit.ErrorBanner(pane="Convert")
        page = self.Gtk.Box()
        page.append(banner)
        stack.add_named(page, "convert")
        stack.add_named(self.Gtk.Label(label="Edit"), "edit")
        stack.set_visible_child_name("edit")
        place = Place()
        place.append(stack)
        self.box.append(place)
        toasts = harness.collect_toasts(self.window)
        banner.show("darktable failed.", "Convert again.")
        self.assertEqual(toasts, ["darktable failed — see Develop"])

    def test_a_long_problem_never_hides_the_next_step(self):
        """Every line is laid out, also in a narrow window; the tooltip
        has the whole problem."""
        self.window.set_default_size(420, 400)
        banner = self.kit.ErrorBanner()
        self.box.append(banner)
        self.window.present()
        problem = "Export failed: " + "a file could not be written, " * 60
        banner.show(problem, "Free some space, then export again.")
        self.assertTrue(harness.wait_until(self.window.get_mapped))
        harness.wait_until(lambda: False, timeout=0.3)

        [text] = harness.banner_texts(self.window)
        self.assertLess(len(text), 400)
        self.assertTrue(text.endswith("… Free some space, then export again."), text)
        [label] = [
            widget
            for widget in harness.walk(banner)
            if isinstance(widget, self.Gtk.Label) and widget.get_text() == text
        ]
        self.assertFalse(label.get_layout().is_ellipsized(), "part of the text is cut off")
        self.assertGreater(label.get_layout().get_line_count(), 3)
        self.assertEqual(banner.get_tooltip_text(), problem.strip())

        banner.show("Export failed", "Try again.")
        self.assertIsNone(banner.get_tooltip_text())

    def test_names_and_texts_are_shortened_at_a_word(self):
        self.assertEqual(self.kit.shorten("two\nlines", 20), "two lines")
        self.assertEqual(self.kit.shorten("one two three four", 14), "one two three…")
        self.assertEqual(self.kit.shorten("/a" * 20, 10), "/a/a/a/a/…")
        self.assertEqual(self.kit.list_names("abcdef"), "a, b, c, d, e, f")
        self.assertEqual(self.kit.list_names("abcdefgh"), "a, b, c, d, e, f and 2 more")

    # --- confirmations -------------------------------------------------------

    def test_a_confirmation_runs_only_on_its_destructive_answer(self):
        calls = []
        dialog = self.kit.confirm(
            self.box,
            f'Delete layout "{TRICKY}"?',
            "Its boxes are deleted.",
            "Delete",
            lambda: calls.append("deleted"),
        )
        self.assertIs(harness.visible_dialog(self.window), dialog)
        self.assertFalse(dialog.get_heading_use_markup())
        self.assertFalse(dialog.get_body_use_markup())
        self.assertIn(f'Delete layout "{TRICKY}"?', harness.dialog_texts(dialog))
        self.assertEqual(dialog.get_default_response(), self.kit.RESPONSE_CANCEL)
        self.assertEqual(dialog.get_close_response(), self.kit.RESPONSE_CANCEL)
        self.assertEqual(
            dialog.get_response_appearance(self.kit.RESPONSE_CONFIRM),
            self.Adw.ResponseAppearance.DESTRUCTIVE,
        )

        harness.respond(dialog, "Cancel")
        self.assertEqual(calls, [])
        self.assertIsNone(harness.visible_dialog(self.window))

        dialog = self.kit.confirm(
            self.box, "Clear the queue?", "2 files leave the list.", "Clear Queue",
            lambda: calls.append("cleared"),
        )
        harness.respond(dialog, "Clear Queue")
        self.assertEqual(calls, ["cleared"])
        self.assertIsNone(harness.visible_dialog(self.window))

    def test_a_message_is_plain_text_with_one_close_answer(self):
        dialog = self.kit.show_message(self.box, "Keyboard Shortcuts", "Ctrl+O <open>")
        self.assertIs(harness.visible_dialog(self.window), dialog)
        self.assertFalse(dialog.get_body_use_markup())
        self.assertIn("Ctrl+O <open>", harness.dialog_texts(dialog))
        harness.respond(dialog, "Close")
        self.assertIsNone(harness.visible_dialog(self.window))

    # --- status light ----------------------------------------------------

    def test_the_status_light_state_is_in_its_accessible_name(self):
        from studio.ui.a11y import accessible_label

        row = self.kit.StatusLightRow("Scanner status", self.kit.LIGHT_IDLE, "Checking…")
        self.box.append(row)
        light = harness.find(row, "img", "Scanner status: Checking…")
        self.assertEqual(row.get_state(), self.kit.LIGHT_IDLE)

        row.set_status(self.kit.LIGHT_OK, f"Ready: {TRICKY}", "epkowa:usb:001")
        self.assertEqual(accessible_label(light), f"Scanner status: Ready: {TRICKY}")
        self.assertTrue(light.has_css_class("success"))
        self.assertFalse(light.has_css_class("dim-label"))
        self.assertIn(f"Ready: {TRICKY}", harness.visible_texts(self.window))
        self.assertFalse(row.get_use_markup())

        row.set_status(self.kit.LIGHT_ERROR, "No scanner found")
        self.assertEqual(accessible_label(light), "Scanner status: No scanner found")
        self.assertTrue(light.has_css_class("error"))
        self.assertFalse(light.has_css_class("success"))
        self.assertEqual(row.get_state(), self.kit.LIGHT_ERROR)

    def test_the_status_light_never_shows_without_words(self):
        row = self.kit.StatusLightRow("Scanner status", self.kit.LIGHT_IDLE, "Checking…")
        with self.assertRaises(ValueError):
            row.set_status(self.kit.LIGHT_OK, "")
        with self.assertRaises(ValueError):
            row.set_status("green", "Ready")
        self.assertEqual(row.get_title(), "Checking…")

    # --- numeric readout -------------------------------------------------

    def test_the_numeric_readout_is_named_with_its_value(self):
        from studio.ui.a11y import accessible_label

        readout = self.kit.NumericReadout("Density", 1.234, "D", digits=2)
        self.box.append(readout)
        self.assertEqual(readout.get_text(), "1.23 D")
        self.assertEqual(accessible_label(readout), "Density: 1.23 D")
        readout.set_value(None)
        self.assertEqual(readout.get_text(), "—")
        self.assertEqual(accessible_label(readout), "Density: —")

    # --- scaffolding -----------------------------------------------------

    def test_the_scaffolding_holds_what_it_is_given(self):
        section = self.kit.ScrollingSection()
        bar = self.kit.ActionBar()
        primary = self.Gtk.Button(label="Run Queue")
        section.append(bar)
        bar.add_primary(primary)
        bar.add(self.Gtk.Button(label="Stop"))
        self.box.append(section)
        self.assertTrue(primary.has_css_class("suggested-action"))
        harness.find(self.window, "button", "Run Queue")
        harness.find(self.window, "button", "Stop")


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class ChooseFilesTests(unittest.TestCase):
    """``kit.choose_files`` and its asynchronous answer (fake dialogs)."""

    @classmethod
    def setUpClass(cls):
        require_display(cls)

    def setUp(self):
        from gi.repository import Adw, Gtk

        from studio.ui import kit

        self.kit = kit
        self.tmp = Path(
            tempfile.mkdtemp(prefix="pn-kit-tests-", dir=_SCRATCH_BASE)
        ).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.window = Adw.Window()
        self.addCleanup(self.window.destroy)
        self.label = Gtk.Label()
        self.window.set_content(self.label)
        self.dialogs = file_dialog_support.patch_file_dialogs(self)
        self.toasts = harness.collect_toasts(self.window)
        self.chosen = []

    def open(self, mode, **kwargs):
        self.kit.choose_files(self.label, mode, "Choose a scan TIFF", self.chosen.append, **kwargs)
        return self.dialogs.last

    def test_the_answer_reaches_the_caller(self):
        dialog = self.open(
            self.kit.OPEN,
            filters=[self.kit.file_filter("TIFF scans", "*.tif", "*.tiff")],
            folder=self.tmp,
        )
        self.assertEqual(dialog.title, "Choose a scan TIFF")
        self.assertEqual(dialog.method, "open")
        self.assertTrue(dialog.modal)
        self.assertIs(dialog.parent, self.window)
        self.assertEqual(dialog.filter_names(), ["TIFF scans"])
        self.assertIs(dialog.default_filter, dialog.filters[0])
        self.assertEqual(dialog.initial_folder, str(self.tmp))

        dialog.choose(self.tmp / f"{TRICKY}.tif")
        self.assertEqual(len(self.chosen), 1)
        self.assertEqual([f.get_path() for f in self.chosen[0]], [str(self.tmp / f"{TRICKY}.tif")])
        self.assertEqual(self.toasts, [])

    def test_several_files_and_a_save_name(self):
        dialog = self.open(self.kit.OPEN_MULTIPLE)
        dialog.choose(self.tmp / "a.tif", self.tmp / "b.tif")
        self.assertEqual([f.get_basename() for f in self.chosen[0]], ["a.tif", "b.tif"])

        dialog = self.open(self.kit.SAVE, name="densilume_scan.tiff")
        self.assertEqual(dialog.method, "save")
        self.assertEqual(dialog.initial_name, "densilume_scan.tiff")

        dialog = self.open(self.kit.SELECT_FOLDER)
        self.assertEqual(dialog.method, "select_folder")
        dialog.choose(self.tmp)
        self.assertEqual(self.chosen[-1][0].get_path(), str(self.tmp))

    def test_a_cancelled_dialog_does_nothing(self):
        self.open(self.kit.OPEN).cancel()
        self.assertEqual(self.chosen, [])
        self.assertEqual(self.toasts, [])

    def test_a_dialog_that_could_not_open_says_so(self):
        self.open(self.kit.OPEN).fail("no portal")
        self.assertEqual(self.chosen, [])
        self.assertEqual(
            self.toasts, [self.kit.CHOOSER_FAILED_TEXT.format(message="no portal")]
        )

    def test_a_missing_starting_folder_is_not_used(self):
        dialog = self.open(self.kit.OPEN, folder=self.tmp / "gone")
        self.assertIsNone(dialog.initial_folder)


if __name__ == "__main__":
    unittest.main()
