"""Issue #426 — the mouse wheel over the settings scrolls them and changes no value.

The Edit pane and the Preview window keep their settings in a column
that scrolls. GTK's sliders and number fields take the mouse wheel even
without the keyboard focus, so scrolling down past one changed it
unnoticed. Now the wheel over any of them scrolls the column.

- ``WheelChangesNoValueTests`` — acceptance boxes 1 and 2: one wheel
  step on every slider and number field in the Edit pane's settings
  column, and in the Preview window's, changes no value. The controls
  are collected by walking the column, so a tool added later is covered
  and the hidden ones count too (before a file is open, none of the Edit
  pane's are showing). A plain GTK slider and number field do change,
  which shows the simulated wheel works.
- ``PictureStillZoomsTests`` — acceptance box 3: the wheel over the
  picture still zooms, in both.
- ``OtherWaysStillWorkTests`` — typing a number and pressing Enter, and
  the arrow keys, still change a number field and a slider; the helper
  takes away only the wheel (dragging and the - and + buttons keep their
  controllers), and the column and its scroll bars keep the wheel.

GUI tests (skipped without a display). No window is presented: the
wheel is one ``scroll`` signal sent to each wheel controller that is
listening, as in ``tests/test_tall_panes.py`` (#407). A key is the
control's own key binding for it. ``HOME`` and the XDG folders point at
a scratch folder, ``subprocess`` is blocked and adapter discovery is
stubbed, so no scanner, installed converter or real settings file is
touched.

Issue: https://github.com/NRC2021/densilume/issues/426

Run from the repo root:

    GTK_A11Y=none python3 -m unittest tests.test_settings_wheel -v
"""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tests import gui_harness  # noqa: E402

_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None

#: How many sliders and number fields each settings column has today
#: (2027-01-01). A tool added later raises the count; a walk that
#: missed the hidden controls would come in under it.
FEWEST_CONTROLS = {"Edit pane": 73, "Preview window": 76}

_GTK_PROBE = (
    "import gi; gi.require_version('Gtk','4.0'); gi.require_version('Adw','1'); "
    "from gi.repository import Adw, Gtk; "
    "import sys; sys.exit(0 if Gtk.init_check() else 1)"
)


def _gtk_available():
    try:
        probe = subprocess.run(
            [sys.executable, "-c", _GTK_PROBE], capture_output=True, timeout=60
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return probe.returncode == 0


GTK_AVAILABLE = _gtk_available()


def _no_subprocess(*_args, **_kwargs):
    raise OSError("tests/test_settings_wheel.py: subprocess is blocked")


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 or a display unavailable")
class _SettingsCase(unittest.TestCase):
    """Builds the Edit pane and the Preview window with scratch settings."""

    @classmethod
    def setUpClass(cls):
        import gi

        gi.require_version("Gtk", "4.0")
        gi.require_version("Adw", "1")
        from gi.repository import Adw, Gdk, Gtk

        cls.Adw = Adw
        cls.Gdk = Gdk
        cls.Gtk = Gtk

    def setUp(self):
        self.tmp = Path(
            tempfile.mkdtemp(prefix="pn-settings-wheel-", dir=_SCRATCH_BASE)
        ).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        home = self.tmp / "home"
        home.mkdir()

        import studio.ui.preview_window as preview_module

        for patcher in (
            mock.patch.dict(
                os.environ,
                {
                    "HOME": str(home),
                    "XDG_CONFIG_HOME": str(home / ".config"),
                    "XDG_CACHE_HOME": str(home / ".cache"),
                    "XDG_DATA_HOME": str(home / ".local" / "share"),
                },
            ),
            mock.patch.object(subprocess, "Popen", _no_subprocess),
            mock.patch.object(preview_module, "get_all_adapters", lambda: []),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        gui_harness.finish_work_before_cleanup(self)

    # --- building ---------------------------------------------------------

    def open_edit_pane(self):
        from studio.settings import Settings
        from studio.ui.edit_page import EditPage

        page = EditPage(
            settings=Settings(path=self.tmp / "edit.json"),
            presets_dir=self.tmp / "presets",
            profiles_dir=self.tmp / "profiles",
        )
        window = self.Gtk.Window()
        window.set_child(page)
        self.addCleanup(window.destroy)
        return page

    def open_preview_window(self):
        from studio.settings import Settings
        from studio.ui.preview_window import PreviewWindow

        window = PreviewWindow(
            settings=Settings(path=self.tmp / "preview.json"),
            presets_dir=self.tmp / "presets",
        )
        self.addCleanup(window.destroy)
        return window

    def open(self, where):
        return {
            "Edit pane": self.open_edit_pane,
            "Preview window": self.open_preview_window,
        }[where]()

    # --- finding ----------------------------------------------------------

    def settings_column(self, root):
        """The scrolling column that holds ``root``'s Adjustments panel."""
        from studio.ui.adjust_panel import AdjustmentPanel

        panel = gui_harness.find_instance(root, AdjustmentPanel)
        column = gui_harness.owner(panel, self.Gtk.ScrolledWindow)
        self.assertIsNotNone(column, "the Adjustments panel does not scroll")
        return column

    def controls(self, column):
        """Every slider and number field in ``column``, shown or not."""
        return [
            widget for widget in gui_harness.walk(column)
            if isinstance(widget, (self.Gtk.Scale, self.Gtk.SpinButton))
        ]

    def named(self, root, cls, name):
        """The one ``cls`` under ``root`` whose accessible name is ``name``."""
        matches = [
            widget for widget in gui_harness.walk(root)
            if isinstance(widget, cls) and gui_harness.accessible_name(widget) == name
        ]
        self.assertEqual(len(matches), 1, f"{len(matches)} {cls.__name__} named {name!r}")
        return matches[0]

    # --- the wheel and the keys -------------------------------------------

    def controllers_of(self, widget, kind):
        """``widget``'s own controllers of ``kind`` that events still reach."""
        found = []
        controllers = widget.observe_controllers()
        for index in range(controllers.get_n_items()):
            controller = controllers.get_item(index)
            if (
                isinstance(controller, kind)
                and controller.get_propagation_phase() != self.Gtk.PropagationPhase.NONE
            ):
                found.append(controller)
        return found

    def listening(self, widget):
        """``widget``'s wheel controllers that events still reach."""
        return self.controllers_of(widget, self.Gtk.EventControllerScroll)

    def turn_wheel(self, control, column=None):
        """One wheel step up over ``control``.

        Every part of ``control`` the pointer can be over hears it, and
        so does every widget between it and ``column`` (the way the
        wheel travels up), but not ``column`` itself: scrolling the
        column is what the wheel is meant to do.
        """
        heard = list(gui_harness.walk(control))
        parent = control.get_parent()
        while parent is not None and parent is not column:
            heard.append(parent)
            parent = parent.get_parent()
        for widget in heard:
            for controller in self.listening(widget):
                controller.emit("scroll", 0.0, -1.0)

    def press_key(self, widget, keyval):
        """Press ``keyval`` (no modifier) on ``widget``, through its key bindings."""
        for controller in self.controllers_of(widget, self.Gtk.ShortcutController):
            for position in range(controller.get_n_items()):
                shortcut = controller.get_item(position)
                trigger = shortcut.get_trigger()
                if (
                    isinstance(trigger, self.Gtk.KeyvalTrigger)
                    and trigger.get_keyval() == keyval
                    and not trigger.get_modifiers()
                ):
                    return shortcut.get_action().activate(
                        self.Gtk.ShortcutActionFlags(0), widget, shortcut.get_arguments()
                    )
        self.fail(f"{type(widget).__name__} has no binding for that key")

    def type_number(self, field, text):
        """Type ``text`` into ``field`` and press Enter.

        Typed keys reach the field's text part through its key
        controller, so that must still be listening.
        """
        entry = next(
            widget for widget in gui_harness.walk(field)
            if isinstance(widget, self.Gtk.Text)
        )
        self.assertTrue(
            self.controllers_of(entry, self.Gtk.EventControllerKey),
            "typed keys no longer reach the field",
        )
        entry.set_text(text)
        entry.emit("activate")  # what Enter does in the field


class WheelChangesNoValueTests(_SettingsCase):
    def test_a_plain_slider_and_number_field_take_the_wheel(self):
        """The reason for the fix, and proof the simulated wheel works."""
        slider = self.Gtk.Scale.new_with_range(self.Gtk.Orientation.HORIZONTAL, 0, 100, 1)
        field = self.Gtk.SpinButton.new_with_range(0, 100, 1)
        for control in (slider, field):
            with self.subTest(control=type(control).__name__):
                self.turn_wheel(control)
                self.assertNotEqual(control.get_value(), 0)

    def check_no_value_changes(self, where):
        column = self.settings_column(self.open(where))
        controls = self.controls(column)
        self.assertGreaterEqual(len(controls), FEWEST_CONTROLS[where])
        self.assertTrue(any(isinstance(c, self.Gtk.Scale) for c in controls))
        self.assertTrue(any(isinstance(c, self.Gtk.SpinButton) for c in controls))
        before = [control.get_value() for control in controls]
        for control in controls:
            self.turn_wheel(control, column)
        changed = [
            f"{type(control).__name__} {gui_harness.accessible_name(control)!r}"
            for control, value in zip(controls, before)
            if control.get_value() != value
        ]
        self.assertEqual(changed, [], f"the wheel changed {len(changed)} of {len(controls)}")

    def test_the_wheel_changes_no_value_in_the_edit_pane(self):
        self.check_no_value_changes("Edit pane")

    def test_the_wheel_changes_no_value_in_the_preview_window(self):
        self.check_no_value_changes("Preview window")


class PictureStillZoomsTests(_SettingsCase):
    def check_zoom(self, where):
        from studio.ui.preview_canvas import PreviewCanvas

        canvas = gui_harness.find_instance(self.open(where), PreviewCanvas)
        canvas.set_preview(None, (2000, 1500), (300, 300))
        zooms = []
        canvas.add_zoom_listener(zooms.append)
        self.assertTrue(self.listening(canvas), "the picture no longer hears the wheel")
        for controller in self.listening(canvas):
            controller.emit("scroll", 0.0, -1.0)
        self.assertTrue(zooms, "the wheel over the picture did not zoom")

    def test_the_wheel_over_the_picture_zooms_in_the_edit_pane(self):
        self.check_zoom("Edit pane")

    def test_the_wheel_over_the_picture_zooms_in_the_preview_window(self):
        self.check_zoom("Preview window")


class OtherWaysStillWorkTests(_SettingsCase):
    """Only the wheel is taken away (issue Assumptions 1 and 3)."""

    def test_typing_a_number_still_changes_it(self):
        column = self.settings_column(self.open_preview_window())
        field = self.named(column, self.Gtk.SpinButton, "Brightness")
        self.assertTrue(gui_harness.is_usable(field))
        self.type_number(field, "12")
        self.assertEqual(field.get_value(), 12)

    def test_the_arrow_keys_still_change_a_number_field_and_a_slider(self):
        column = self.settings_column(self.open_preview_window())
        field = self.named(column, self.Gtk.SpinButton, "Contrast")
        slider = self.named(column, self.Gtk.Scale, "Shadows Cyan–Red offset")
        for control, key in ((field, self.Gdk.KEY_Up), (slider, self.Gdk.KEY_Right)):
            with self.subTest(control=gui_harness.accessible_name(control)):
                self.assertTrue(gui_harness.is_usable(control))
                before = control.get_value()
                self.press_key(control, key)
                self.assertGreater(control.get_value(), before)

    def phases(self, root):
        """(part, controller, phase) for every controller under ``root``."""
        found = []
        for part in gui_harness.walk(root):
            controllers = part.observe_controllers()
            for index in range(controllers.get_n_items()):
                controller = controllers.get_item(index)
                found.append((part, controller, controller.get_propagation_phase()))
        return found

    def test_only_the_wheel_is_taken_away(self):
        """Dragging, typing, the - and + buttons and the keys keep their controllers."""
        from studio.ui import kit

        column = self.Gtk.ScrolledWindow()
        box = self.Gtk.Box(orientation=self.Gtk.Orientation.VERTICAL)
        column.set_child(box)
        box.append(self.Gtk.Scale.new_with_range(self.Gtk.Orientation.HORIZONTAL, 0, 100, 1))
        box.append(self.Gtk.SpinButton.new_with_range(0, 100, 1))
        box.append(self.Adw.SpinRow.new_with_range(0, 100, 1))
        before = self.phases(column)
        kit.leave_wheel_to_column(column)
        controls = self.controls(column)
        self.assertEqual(len(controls), 3)  # the SpinRow's field included
        for part, controller, phase in before:
            with self.subTest(part=type(part).__name__, controller=type(controller).__name__):
                in_a_control = any(part is c or part.is_ancestor(c) for c in controls)
                if in_a_control and isinstance(controller, self.Gtk.EventControllerScroll):
                    self.assertEqual(
                        controller.get_propagation_phase(), self.Gtk.PropagationPhase.NONE
                    )
                else:
                    self.assertEqual(controller.get_propagation_phase(), phase)

    def test_the_column_and_its_scroll_bars_keep_the_wheel(self):
        for where in ("Edit pane", "Preview window"):
            with self.subTest(where=where):
                column = self.settings_column(self.open(where))
                self.assertTrue(self.listening(column), "the column no longer scrolls")
                bars = [
                    widget for widget in gui_harness.walk(column)
                    if isinstance(widget, self.Gtk.Scrollbar)
                ]
                self.assertTrue(bars)
                for bar in bars:
                    self.assertTrue(
                        any(self.listening(part) for part in gui_harness.walk(bar)),
                        "a scroll bar no longer hears the wheel",
                    )


if __name__ == "__main__":
    unittest.main()
