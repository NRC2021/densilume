"""Issue #300 — Load Settings with a partial-strength film look keeps the file.

Before this fix, Load Settings from Capture in the Preview window threw
away EVERY setting in a settings file whose film look was below full
strength (for example Portra 400 at 50%, which the Edit pane can save).
It said ``Saved settings for <name> could not be read — using
defaults`` and gave the exposure the defaults, and a following Save
Settings to Capture then wrote those defaults over the file.

An exposure can only hold a film look at full strength. River's rule
(2026-12-21, the same as #238's option B and as Paste): the look loads
at full strength and the toast says so; every other setting in the file
is kept; a really damaged file still falls back to defaults with
today's message; loading never changes the file on disk. A following
Save Settings to Capture never writes a changed strength over the
file's look unless the user changed the look.

All tests drive the window the way GTK does: the Load button's
``clicked`` signal opens a (stubbed) file chooser whose ``response``
signal handler gets ``ACCEPT``, the Save button is clicked, and a look
is picked through the dropdown's ``selected`` property. The scanner is
stubbed (a hard project constraint).

Issue: https://github.com/NRC2021/densilume/issues/300

Run from the repo root:

    python3 -m unittest tests.test_load_partial_film_look -v
"""

import json
import sys
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from studio import filmprofiles  # noqa: E402
from studio import recipe as recipe_module  # noqa: E402
from tests.test_scan_full_recipe import (  # noqa: E402
    CURVES_OP,
    GTK_AVAILABLE,
    RETOUCH_OP,
    SHARPEN_OP,
    _WindowCase,
    gradient_image,
)

PORTRA = filmprofiles.PROFILES[0]["id"]
PORTRA_NAME = filmprofiles.PROFILES[0]["name"]

#: Portra 400 at half strength, as the Edit pane can save it (#202).
HALF_LOOK = {"op": "film_look", "v": 1, "profile": PORTRA, "strength": 0.5}

if GTK_AVAILABLE:
    import studio.ui.preview_window as preview_window_module


class FakeChooser:
    """Stands in for ``Gtk.FileChooserNative``: no real dialog opens.

    The window connects its ``response`` handler; :meth:`choose` then
    calls it the way GTK does when the user picks a file and presses Open.
    """

    last = None

    def __init__(self, **_kwargs):
        self._handlers = []
        self._path = None
        FakeChooser.last = self

    def add_filter(self, _filter):
        pass

    def connect(self, signal, handler):
        assert signal == "response", signal
        self._handlers.append(handler)

    def show(self):
        pass

    def destroy(self):
        pass

    def get_file(self):
        from gi.repository import Gio

        return Gio.File.new_for_path(self._path)

    def choose(self, path):
        from gi.repository import Gtk

        self._path = str(path)
        for handler in self._handlers:
            handler(self, Gtk.ResponseType.ACCEPT)


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class LoadPartialFilmLookTests(_WindowCase):
    """Load Settings from Capture on a file with a look below full strength."""

    def setUp(self):
        super().setUp()
        self.window = self.make_window(boxes=((0, 0, 200, 150),))
        self.toasts = []
        self.window._toast = self.toasts.append

    def write_capture(self, name, *ops):
        """A capture TIFF with ``ops`` in its settings file; returns its path."""
        capture = self.tmp / name
        gradient_image().save(capture, format="TIFF")
        if ops:
            recipe_module.save_sidecar(recipe_module.Recipe(ops=list(ops)), capture)
        return capture

    def click_load(self, capture):
        """Load Settings from Capture…, then pick ``capture`` and press Open."""
        from gi.repository import Gtk

        with mock.patch.object(Gtk, "FileChooserNative", FakeChooser), \
                mock.patch.object(self.window, "_request_live_preview"):
            self.window._load_recipe_button.emit("clicked")
            FakeChooser.last.choose(capture)

    def click_save(self):
        self.window._save_recipe_button.emit("clicked")

    def panel_look(self):
        return self.panel_ops(self.window).get("film_look")

    def saved_ops(self, capture):
        loaded = recipe_module.load_sidecar(capture)
        self.assertEqual(loaded["status"], "loaded", loaded["message"])
        return {op["op"]: op for op in loaded["recipe"].ops}

    def loaded_at_full_toast(self, name, tools=None):
        text = f"Settings loaded from {name}"
        if tools:
            text += f" — not applied in this window: {tools}"
        return (
            text
            + f" — film profile {PORTRA_NAME} loaded at full strength (saved at 50%)"
        )

    # --- the issue's first test box ------------------------------------

    def test_partial_look_keeps_sharpen_and_curve_and_loads_at_full(self):
        """A look at 0.5, a sharpen and a curve: nothing else is dropped.

        Fails before the fix: every setting fell back to the defaults.
        """
        other = self.write_capture("other.tiff", HALF_LOOK, CURVES_OP, SHARPEN_OP)
        sidecar = recipe_module.sidecar_path(other)
        before = (other.read_bytes(), sidecar.read_bytes())

        self.click_load(other)

        exposure = self.window._canvas.exposures[0]
        self.assertEqual(exposure["sharpen"], SHARPEN_OP["amount"])
        self.assertEqual([op["op"] for op in exposure["extra_ops"]], ["curves"])
        self.assertEqual(exposure["profile"], PORTRA)
        shown = self.panel_ops(self.window)
        self.assertEqual(shown["curves"]["master"], CURVES_OP["master"])
        self.assertEqual(shown["sharpen"]["amount"], SHARPEN_OP["amount"])
        self.assertEqual(self.panel_look(), dict(HALF_LOOK, strength=1.0))
        self.assertEqual(self.toasts, [self.loaded_at_full_toast("other.tiff")])
        # Loading only ever reads the capture and its settings file.
        self.assertEqual((other.read_bytes(), sidecar.read_bytes()), before)

    def test_left_out_strokes_and_the_full_strength_look_are_both_named(self):
        other = self.write_capture("other.tiff", RETOUCH_OP, HALF_LOOK, SHARPEN_OP)
        self.click_load(other)
        self.assertEqual(
            self.toasts, [self.loaded_at_full_toast("other.tiff", tools="retouch")]
        )
        self.assertEqual(self.window._canvas.exposures[0]["sharpen"], 1.5)

    def test_a_full_strength_look_loads_with_the_plain_message(self):
        other = self.write_capture(
            "other.tiff", dict(HALF_LOOK, strength=1.0), SHARPEN_OP
        )
        self.click_load(other)
        self.assertEqual(self.toasts, ["Settings loaded from other.tiff"])
        self.assertEqual(self.panel_look()["strength"], 1.0)

    # --- the issue's second test box -----------------------------------

    def test_a_damaged_file_still_falls_back_to_defaults(self):
        damaged = self.write_capture("damaged.tiff")
        sidecar = recipe_module.sidecar_path(damaged)
        for text in (
            "{bad",
            # Valid JSON, but the look's strength is outside 0..1.
            json.dumps(
                dict(
                    recipe_module.Recipe(ops=[SHARPEN_OP]).to_dict(),
                    ops=[dict(HALF_LOOK, strength=2.0), SHARPEN_OP],
                )
            ),
        ):
            with self.subTest(text=text[:40]):
                sidecar.write_text(text, encoding="utf-8")
                self.toasts.clear()
                with mock.patch.object(self.window, "_request_live_preview"):
                    self.window._adjust_panel.tools["sharpen"].row.set_value(3.0)
                self.click_load(damaged)
                exposure = self.window._canvas.exposures[0]
                self.assertEqual(exposure["sharpen"], 0.0)
                self.assertIsNone(exposure["profile"])
                self.assertEqual(exposure["extra_ops"], [])
                self.assertEqual(
                    self.toasts,
                    ["Saved settings for damaged.tiff could not be read — using defaults"],
                )
                self.assertEqual(sidecar.read_text(encoding="utf-8"), text)

    # --- a following Save Settings to Capture --------------------------

    def scanned_capture_with(self, *ops):
        """Scan exposure 1, then give its settings file ``ops`` (Edit pane)."""
        self.run_session(self.window)
        capture = self.tmp / "roll_exposure01.tiff"
        self.assertEqual(
            self.window._canvas.exposures[0]["capture_path"], str(capture)
        )
        recipe_module.save_sidecar(recipe_module.Recipe(ops=list(ops)), capture)
        return capture

    def test_save_right_after_load_keeps_the_files_strength(self):
        """Load, then Save over the same file: the look stays at 0.5."""
        capture = self.scanned_capture_with(HALF_LOOK, CURVES_OP, SHARPEN_OP)
        self.click_load(capture)
        self.toasts.clear()
        self.click_save()
        saved = self.saved_ops(capture)
        self.assertEqual(saved["film_look"], HALF_LOOK)
        self.assertEqual(saved["curves"]["master"], CURVES_OP["master"])
        self.assertEqual(saved["sharpen"], SHARPEN_OP)
        self.assertEqual(
            self.toasts,
            [
                "Settings saved beside roll_exposure01.tiff — kept from the "
                "existing settings: film profile strength 50%"
            ],
        )

    def test_another_setting_changed_keeps_the_looks_strength(self):
        capture = self.scanned_capture_with(HALF_LOOK, SHARPEN_OP)
        self.click_load(capture)
        with mock.patch.object(self.window, "_request_live_preview"):
            self.window._adjust_panel.tools["sharpen"].row.set_value(2.5)
        self.click_save()
        saved = self.saved_ops(capture)
        self.assertEqual(saved["film_look"], HALF_LOOK)
        self.assertEqual(saved["sharpen"]["amount"], 2.5)

    def test_a_look_picked_after_load_is_saved_at_full_strength(self):
        """The user changed the look: Save writes what the window shows."""
        capture = self.scanned_capture_with(HALF_LOOK, SHARPEN_OP)
        self.click_load(capture)
        tool = self.window._adjust_panel.tools["film_look"]
        with mock.patch.object(self.window, "_request_live_preview"):
            tool.dropdown.set_selected(3)
            tool.dropdown.set_selected(1)  # ... and back to Portra 400
        self.assertEqual(tool.profile_ids[1], PORTRA)
        self.toasts.clear()
        self.click_save()
        self.assertEqual(
            self.saved_ops(capture)["film_look"], dict(HALF_LOOK, strength=1.0)
        )
        self.assertEqual(
            self.toasts, ["Settings saved beside roll_exposure01.tiff"]
        )

    def test_a_look_turned_off_after_load_is_not_brought_back(self):
        capture = self.scanned_capture_with(HALF_LOOK, SHARPEN_OP)
        self.click_load(capture)
        with mock.patch.object(self.window, "_request_live_preview"):
            self.window._adjust_panel.tools["film_look"].dropdown.set_selected(0)
        self.click_save()
        self.assertNotIn("film_look", self.saved_ops(capture))

    def test_a_paste_after_load_is_saved_as_pasted(self):
        capture = self.scanned_capture_with(HALF_LOOK, SHARPEN_OP)
        self.click_load(capture)
        self.paste(self.window, dict(HALF_LOOK, strength=1.0))
        self.click_save()
        self.assertEqual(
            self.saved_ops(capture)["film_look"], dict(HALF_LOOK, strength=1.0)
        )

    def test_save_to_another_capture_writes_what_the_window_shows(self):
        """Settings loaded from another file: this capture gets full strength."""
        capture = self.scanned_capture_with(SHARPEN_OP)
        other = self.write_capture("other.tiff", HALF_LOOK, SHARPEN_OP)
        self.click_load(other)
        self.toasts.clear()
        self.click_save()
        self.assertEqual(
            self.saved_ops(capture)["film_look"], dict(HALF_LOOK, strength=1.0)
        )
        self.assertEqual(
            self.toasts, ["Settings saved beside roll_exposure01.tiff"]
        )
        self.assertEqual(self.saved_ops(other)["film_look"], HALF_LOOK)

    def test_a_scan_after_load_renders_and_records_full_strength(self):
        """The scan applies what the window shows, and its file says so."""
        other = self.write_capture("other.tiff", HALF_LOOK, SHARPEN_OP)
        self.click_load(other)
        self.run_session(self.window)
        capture = self.tmp / "roll_exposure01.tiff"
        self.assertEqual(
            self.saved_ops(capture)["film_look"], dict(HALF_LOOK, strength=1.0)
        )


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class StrengthPercentTests(unittest.TestCase):
    """How the toasts write a strength: whole percent, never a false 0 or 100."""

    def test_percent(self):
        percent = preview_window_module._strength_percent
        for strength, text in (
            (0.5, "50"), (0.333, "33"), (0.0, "0"), (0.004, "1"), (0.996, "99"),
        ):
            with self.subTest(strength=strength):
                self.assertEqual(percent(strength), text)


if __name__ == "__main__":
    unittest.main()
