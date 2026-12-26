"""An empty Edit pane has its own ``Open Files…`` button (issue #372).

With no file open, the Edit pane shows only its message; the file-list
``Open Files…`` button lives inside the editor, which stays hidden until
a file is open. These tests check that the empty pane offers the same
button, that it runs the same chooser as the file-list button, that a
chosen TIFF opens, and that a cancelled chooser changes nothing.

GUI tests (skipped without a display). ``Gtk.FileDialog`` is replaced by
a recorder, so no real chooser opens; ``render_proxy`` is stubbed as in
``tests/test_edit_page.py``. The widgets are found by walking the widget
tree, by role (``Gtk.Button``) and label, not through private attributes.
Every test builds its own TIFF and checks its bytes are unchanged
afterwards. No scanner and no installed tool is touched.

Issue: https://github.com/NRC2021/densilume/issues/372

Run from the repo root:

    xvfb-run -a python3 -m unittest tests.test_edit_page_empty -v
"""

import os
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


def _walk(widget):
    """Yield ``widget`` and every widget below it."""
    yield widget
    child = widget.get_first_child()
    while child is not None:
        yield from _walk(child)
        child = child.get_next_sibling()


class _RecordingDialog:
    """Stands in for ``Gtk.FileDialog``: records what the page asks for."""

    made = []

    def __init__(self, title=None):
        self.title = title
        self.filter_names = None
        self.callback = None
        _RecordingDialog.made.append(self)

    def set_filters(self, filters):
        self.filter_names = [
            filters.get_item(index).get_name()
            for index in range(filters.get_n_items())
        ]

    def open_multiple(self, _parent, _cancellable, callback):
        self.callback = callback


class _Chosen:
    """The list model ``open_multiple_finish`` returns."""

    def __init__(self, paths):
        from gi.repository import Gio

        self._items = [Gio.File.new_for_path(str(path)) for path in paths]

    def get_n_items(self):
        return len(self._items)

    def get_item(self, index):
        return self._items[index]


class _Source:
    """The dialog object handed to the page's chooser callback."""

    def __init__(self, chosen=None, error=None):
        self._chosen = chosen
        self._error = error

    def open_multiple_finish(self, _result):
        if self._error is not None:
            raise self._error
        return self._chosen


class EmptyEditPaneOpenFilesTests(unittest.TestCase):
    """The empty Edit pane can open files itself (skips without a display)."""

    @classmethod
    def setUpClass(cls):
        try:
            import gi

            gi.require_version("Gtk", "4.0")
            gi.require_version("Adw", "1")
            from gi.repository import GLib, Gtk
        except Exception as exc:  # pragma: no cover - env dependent
            raise unittest.SkipTest(f"GTK/libadwaita unavailable: {exc}")
        if not Gtk.init_check():
            raise unittest.SkipTest("no display available for GUI wiring tests")
        try:
            Gtk.Window()  # canary: some setups pass init_check but fail here
        except RuntimeError as exc:
            raise unittest.SkipTest(f"display unusable: {exc}")
        cls.Gtk = Gtk
        cls.GLib = GLib

    def setUp(self):
        from PIL import Image

        from studio.ui import edit_page

        self.edit_page = edit_page
        self.tmp = Path(
            tempfile.mkdtemp(prefix="pn-edit-empty-", dir=_SCRATCH_BASE)
        ).resolve()
        self.src = self.tmp / "a.tiff"
        Image.new("RGB", (64, 48), (120, 90, 60)).save(self.src)
        self.src_bytes = self.src.read_bytes()
        _RecordingDialog.made = []
        self.patches = [
            mock.patch("studio.render.render_proxy", side_effect=lambda image, recipe: image),
            mock.patch.object(self.Gtk, "FileDialog", _RecordingDialog),
        ]
        for patch in self.patches:
            patch.start()
            self.addCleanup(patch.stop)
        # Opening a file loads it on a worker thread: let that land here,
        # never in a later test (#403).
        gui_harness.finish_work_before_cleanup(self)
        self.page = edit_page.EditPage(presets_dir=self.tmp / "presets")

    def tearDown(self):
        self.assertEqual(self.src.read_bytes(), self.src_bytes, "a.tiff was modified")

    def _stack(self):
        stacks = [w for w in _walk(self.page) if isinstance(w, self.Gtk.Stack)]
        self.assertTrue(stacks, "the Edit pane has no stack")
        return stacks[0]

    def _shown_open_button(self):
        """The ``Open Files…`` button on the page the stack shows now."""
        shown = self._stack().get_visible_child()
        buttons = [
            w
            for w in _walk(shown)
            if isinstance(w, self.Gtk.Button)
            and w.get_label() == self.edit_page.OPEN_FILES_LABEL
        ]
        self.assertEqual(
            len(buttons), 1,
            f"expected one Open Files… button on the shown page, found {len(buttons)}",
        )
        return buttons[0]

    def test_the_empty_pane_shows_an_open_files_button(self):
        """With nothing open: the message plus a named ``Open Files…``."""
        self.assertIsNone(self.page.get_current_path())
        self.assertEqual(self._stack().get_visible_child_name(), "empty")
        shown = self._stack().get_visible_child()
        messages = [
            w.get_label() for w in _walk(shown) if isinstance(w, self.Gtk.Label)
        ]
        self.assertIn(self.edit_page.EMPTY_STATE_TEXT, messages)
        button = self._shown_open_button()
        self.assertTrue(button.get_visible())
        self.assertTrue(button.get_sensitive())
        # Issue #254: the one naming helper records the name it gives.
        from studio.ui.a11y import accessible_label

        self.assertEqual(accessible_label(button), self.edit_page.OPEN_FILES_LABEL)

    def test_it_runs_the_same_chooser_and_opens_the_chosen_tiff(self):
        """The empty button's chooser opens a TIFF into the editor.

        The file-list button, once visible, asks for exactly the same
        chooser (title and filters).
        """
        self._shown_open_button().emit("clicked")
        self.assertEqual(len(_RecordingDialog.made), 1)
        from_empty = _RecordingDialog.made[0]
        self.assertEqual(from_empty.title, self.edit_page.OPEN_FILES_LABEL)
        self.assertIn("TIFF scans", from_empty.filter_names)

        from_empty.callback(_Source(_Chosen([self.src])), None)
        self.assertEqual(self.page.get_current_path(), str(self.src))
        self.assertEqual(self._stack().get_visible_child_name(), "editor")

        self._shown_open_button().emit("clicked")
        self.assertEqual(len(_RecordingDialog.made), 2)
        from_list = _RecordingDialog.made[1]
        self.assertEqual(from_list.title, from_empty.title)
        self.assertEqual(from_list.filter_names, from_empty.filter_names)

    def test_a_cancelled_chooser_leaves_the_empty_pane_as_it_was(self):
        """Dismissing the chooser opens nothing and keeps the message."""
        self._shown_open_button().emit("clicked")
        dialog = _RecordingDialog.made[0]
        dialog.callback(_Source(error=self.GLib.Error("Dismissed by user")), None)
        self.assertIsNone(self.page.get_current_path())
        self.assertEqual(self._stack().get_visible_child_name(), "empty")
        self._shown_open_button()  # still there, still the only one


if __name__ == "__main__":
    unittest.main()
