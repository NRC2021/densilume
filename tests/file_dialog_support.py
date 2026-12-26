"""A stand-in for ``Gtk.FileDialog``, so no real file chooser opens (issue #255).

Every file chooser in the app is a ``Gtk.FileDialog`` opened through
``studio.ui.kit.choose_files``: the dialog answers later, through a
callback and its ``*_finish`` method, and a dismissed dialog finishes
with a ``GLib.Error``. A test must never open the real one (it would
appear on the desktop), so it patches ``Gtk.FileDialog`` with
:class:`FakeFileDialog` and answers the dialog itself:

    with file_dialog_support.fake_file_dialogs() as dialogs:
        window.activate_action("win.open-file", None)
    dialog = dialogs.last
    self.assertEqual(dialog.title, "Choose a scan TIFF")
    dialog.choose(path)      # or dialog.cancel()

Not a test module itself; test files import it as
``from tests import file_dialog_support``. GTK is imported lazily.

Issue: https://github.com/NRC2021/densilume/issues/255

Run the tests that use it from the repo root, e.g.:

    GTK_A11Y=none python3 -m unittest tests.test_file_dialogs -v
"""

import contextlib
from unittest import mock


def _gtk():
    import gi

    gi.require_version("Gtk", "4.0")
    from gi.repository import Gio, GLib, Gtk

    return Gio, GLib, Gtk


class _Answer:
    """The opaque "result" a fake dialog hands its callback."""

    def __init__(self, files=None, error=None):
        self.files = files
        self.error = error


class FakeFileDialog:
    """Records what the app asked a file dialog for; the test answers it.

    Attributes after the app opened it: ``title``, ``method`` (``open``,
    ``open_multiple``, ``save`` or ``select_folder``), ``parent``,
    ``filters`` (each ``(name, patterns)`` is not readable from GTK, so
    the ``Gtk.FileFilter`` objects themselves), ``initial_folder`` (a
    path or None), ``initial_name`` and ``modal``.
    """

    def __init__(self, recorder=None, **props):
        self._recorder = recorder
        self.title = props.get("title")
        self.modal = props.get("modal")
        self.method = None
        self.parent = None
        self.filters = []
        self.default_filter = None
        self.initial_folder = None
        self.initial_name = None
        self._callback = None
        if recorder is not None:
            recorder.dialogs.append(self)

    # --- what the app calls --------------------------------------------

    def set_title(self, title):
        self.title = title

    def set_modal(self, modal):
        self.modal = modal

    def set_filters(self, store):
        self.filters = [store.get_item(i) for i in range(store.get_n_items())]

    def set_default_filter(self, entry):
        self.default_filter = entry

    def set_initial_folder(self, folder):
        self.initial_folder = folder.get_path() if folder is not None else None

    def set_initial_name(self, name):
        self.initial_name = name

    def _begin(self, method, parent, _cancellable, callback):
        self.method = method
        self.parent = parent
        self._callback = callback

    def open(self, parent, cancellable, callback):
        self._begin("open", parent, cancellable, callback)

    def open_multiple(self, parent, cancellable, callback):
        self._begin("open_multiple", parent, cancellable, callback)

    def save(self, parent, cancellable, callback):
        self._begin("save", parent, cancellable, callback)

    def select_folder(self, parent, cancellable, callback):
        self._begin("select_folder", parent, cancellable, callback)

    def _finish(self, result):
        if result.error is not None:
            raise result.error
        return result.files

    open_finish = save_finish = select_folder_finish = _finish

    def open_multiple_finish(self, result):
        Gio, _GLib, Gtk = _gtk()
        if result.error is not None:
            raise result.error
        store = Gio.ListStore.new(Gio.File)
        for file in result.files:
            store.append(file)
        return store

    # --- what the test calls -------------------------------------------

    def filter_names(self):
        """The names of the dialog's filters, in order."""
        return [entry.get_name() for entry in self.filters]

    def _answer(self, result):
        if self._callback is None:
            raise AssertionError("the app never opened this file dialog")
        callback, self._callback = self._callback, None
        callback(self, result)

    def choose(self, *paths):
        """Answer as a person who picked ``paths`` (local paths or URIs)."""
        Gio, _GLib, _Gtk = _gtk()
        files = [
            Gio.File.new_for_uri(p) if "://" in str(p) else Gio.File.new_for_path(str(p))
            for p in paths
        ]
        if self.method == "open_multiple":
            self._answer(_Answer(files=files))
        else:
            if len(files) != 1:
                raise AssertionError(f"{self.method} picks one file, not {len(files)}")
            self._answer(_Answer(files=files[0]))

    def cancel(self):
        """Answer as a person who closed the dialog without choosing."""
        _Gio, GLib, Gtk = _gtk()
        error = GLib.Error.new_literal(
            Gtk.DialogError.quark(), "Dismissed by user", int(Gtk.DialogError.DISMISSED)
        )
        self._answer(_Answer(error=error))

    def fail(self, message="the portal is not available"):
        """Answer as a dialog that could not open at all."""
        _Gio, GLib, Gtk = _gtk()
        error = GLib.Error.new_literal(
            Gtk.DialogError.quark(), message, int(Gtk.DialogError.FAILED)
        )
        self._answer(_Answer(error=error))


class DialogRecorder:
    """Every fake file dialog the app opened while patched."""

    def __init__(self):
        self.dialogs = []

    @property
    def last(self):
        if not self.dialogs:
            raise AssertionError("the app opened no file dialog")
        return self.dialogs[-1]

    def __len__(self):
        return len(self.dialogs)


@contextlib.contextmanager
def fake_file_dialogs():
    """Patch ``Gtk.FileDialog`` with :class:`FakeFileDialog`; yield a recorder."""
    _Gio, _GLib, Gtk = _gtk()
    recorder = DialogRecorder()
    with mock.patch.object(
        Gtk, "FileDialog", lambda **props: FakeFileDialog(recorder, **props)
    ):
        yield recorder


def patch_file_dialogs(test_case):
    """Patch ``Gtk.FileDialog`` for the rest of ``test_case``; return the recorder."""
    manager = fake_file_dialogs()
    recorder = manager.__enter__()
    test_case.addCleanup(manager.__exit__, None, None, None)
    return recorder
