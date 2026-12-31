"""Issue #407 — every control on a tall pane can be reached on a laptop.

Scan, Convert, Export, Calibration and Queue scroll when the window is
shorter than the pane. The heading and the error banner stay in place,
the pane follows the keyboard focus, and the mouse wheel over a number
field scrolls the pane instead of changing the number.

Each pane is built on its own in a window 700 px high, with temporary
settings. No scanner and no converter is touched.

Issue: https://github.com/NRC2021/densilume/issues/407

Run from the repo root:

    GTK_A11Y=none python3 -m unittest tests.test_tall_panes -v
"""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tests import gui_harness  # noqa: E402

_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None

WINDOW_SIZE = (900, 700)
#: The tallest a pane may insist on being.
TALLEST_PANE = 600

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


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 or a display unavailable")
class _PaneCase(unittest.TestCase):
    #: Pane -> the words of its last control.
    LAST_CONTROLS = {
        "Scan": "Start Scan",
        "Convert": "Results",
        "Export": "Export Archive",
        "Calibration": "Save darktable XMP preset",
        "Queue": "Run Queue",
    }

    @classmethod
    def setUpClass(cls):
        import gi

        gi.require_version("Gtk", "4.0")
        gi.require_version("Adw", "1")
        from gi.repository import Adw, Gtk

        from studio.ui import kit

        Adw.init()
        cls.Adw = Adw
        cls.Gtk = Gtk
        cls.kit = kit

    def open_pane(self, name):
        """The pane ``name``, laid out in a window 700 px high."""
        from studio.settings import Settings
        from studio.ui.calibration_page import CalibrationPage
        from studio.ui.convert_page import ConvertPage
        from studio.ui.export_page import ExportPage
        from studio.ui.queue_page import QueuePage
        from studio.ui.scan_page import ScanPage

        folder = Path(tempfile.mkdtemp(prefix="pn-tall-panes-", dir=_SCRATCH_BASE))
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        settings = Settings(path=folder / "settings.json")
        pane = {
            "Scan": lambda: ScanPage(settings=settings),
            "Convert": lambda: ConvertPage(settings=settings),
            "Export": lambda: ExportPage(settings=settings),
            "Calibration": CalibrationPage,
            "Queue": lambda: QueuePage(settings=settings),
        }[name]()
        window = self.Gtk.Window()
        window.set_default_size(*WINDOW_SIZE)
        window.set_child(pane)
        self.addCleanup(window.destroy)
        window.present()
        self.assertTrue(
            gui_harness.wait_until(lambda: self.get_body(pane).get_height() > 0)
        )
        return pane

    def get_body(self, pane):
        """The part of ``pane`` that scrolls and is showing."""
        return next(
            widget for widget in gui_harness.walk(pane)
            if isinstance(widget, self.kit.ScrollingSection) and widget.get_mapped()
        )

    def find_words(self, pane, words):
        """The button or heading in ``pane`` that says ``words``."""
        return next(
            widget for widget in gui_harness.walk(pane)
            if isinstance(widget, self.Gtk.Label)
            and widget.get_label() == words
            and widget.get_mapped()
        )

    def is_in_view(self, widget, container):
        """True when all of ``widget`` is inside ``container``'s height."""
        found, bounds = widget.compute_bounds(container)
        return (
            found
            and bounds.get_y() >= 0
            and bounds.get_y() + bounds.get_height() <= container.get_height()
        )


class EveryControlCanBeReachedTests(_PaneCase):
    def test_the_last_control_scrolls_into_view(self):
        for name, words in self.LAST_CONTROLS.items():
            with self.subTest(pane=name):
                pane = self.open_pane(name)
                body = self.get_body(pane)
                control = self.find_words(pane, words)
                adjustment = body.get_vadjustment()
                adjustment.set_value(adjustment.get_upper())
                self.assertTrue(
                    gui_harness.wait_until(lambda: self.is_in_view(control, body)),
                    f"{words} is out of reach",
                )

    def test_no_pane_insists_on_more_height_than_a_laptop_has(self):
        for name in self.LAST_CONTROLS:
            with self.subTest(pane=name):
                pane = self.open_pane(name)
                smallest = pane.measure(self.Gtk.Orientation.VERTICAL, WINDOW_SIZE[0])[0]
                self.assertLessEqual(smallest, TALLEST_PANE)

    def test_every_queue_mode_fits(self):
        pane = self.open_pane("Queue")
        for mode in ("Convert", "Apply Preset", "Scan Jobs"):
            with self.subTest(mode=mode):
                gui_harness.find_labelled(pane, "toggle-button", mode).set_active(True)
                gui_harness.wait_idle()
                smallest = pane.measure(self.Gtk.Orientation.VERTICAL, WINDOW_SIZE[0])[0]
                self.assertLessEqual(smallest, TALLEST_PANE)

    def test_an_empty_queue_shows_its_words(self):
        """They sat below the edge of a 200 px list, under the picture."""
        pane = self.open_pane("Queue")
        body = self.get_body(pane)
        hint = self.find_words(
            pane, "Add scan files to batch-convert them all in one go."
        )
        empty_page = gui_harness.owner(hint, self.Adw.StatusPage)
        self.assertTrue(self.is_in_view(hint, empty_page))
        self.assertTrue(self.is_in_view(hint, body))

    def test_the_pane_follows_the_keyboard_focus(self):
        pane = self.open_pane("Calibration")
        body = self.get_body(pane)
        last_field = [
            widget for widget in gui_harness.walk(pane)
            if isinstance(widget, self.Gtk.SpinButton)
        ][-1]
        self.assertFalse(self.is_in_view(last_field, body), "it must start out of view")
        last_field.grab_focus()
        self.assertTrue(
            gui_harness.wait_until(lambda: self.is_in_view(last_field, body))
        )


class HeadingStaysTests(_PaneCase):
    def test_an_error_is_seen_when_the_pane_is_scrolled_to_its_end(self):
        for name in self.LAST_CONTROLS:
            with self.subTest(pane=name):
                pane = self.open_pane(name)
                adjustment = self.get_body(pane).get_vadjustment()
                adjustment.set_value(adjustment.get_upper())
                banner = gui_harness.find_instance(pane, self.kit.ErrorBanner)
                banner.show("The disk is full.", "Free some space.", action="Test")
                self.assertTrue(
                    gui_harness.wait_until(
                        lambda: banner.get_height() > 0 and self.is_in_view(banner, pane)
                    )
                )
                self.assertTrue(self.is_in_view(self.find_words(pane, name), pane))


class MouseWheelTests(_PaneCase):
    def turn_wheel(self, widget):
        """Send one wheel step to every part of ``widget`` that listens."""
        for part in gui_harness.walk(widget):
            controllers = part.observe_controllers()
            for index in range(controllers.get_n_items()):
                controller = controllers.get_item(index)
                if (
                    isinstance(controller, self.Gtk.EventControllerScroll)
                    and controller.get_propagation_phase()
                    != self.Gtk.PropagationPhase.NONE
                ):
                    controller.emit("scroll", 0.0, -1.0)

    def test_an_ordinary_number_field_takes_the_wheel(self):
        """The reason for the fix: GTK's own field changes its number."""
        field = self.Gtk.SpinButton.new_with_range(0, 100, 1)
        self.turn_wheel(field)
        self.assertEqual(field.get_value(), 1)

    def test_the_wheel_changes_no_number_on_a_pane_that_scrolls(self):
        for name, count in (("Convert", 3), ("Export", 1), ("Calibration", 4), ("Queue", 3)):
            with self.subTest(pane=name):
                fields = [
                    widget for widget in gui_harness.walk(self.open_pane(name))
                    if isinstance(widget, self.Gtk.SpinButton)
                ]
                self.assertEqual(len(fields), count)
                before = [field.get_value() for field in fields]
                for field in fields:
                    self.turn_wheel(field)
                self.assertEqual([field.get_value() for field in fields], before)


if __name__ == "__main__":
    unittest.main()
