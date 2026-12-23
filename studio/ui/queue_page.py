"""Queue pane — batch conversion, preset apply and scan jobs (issue #103).

The pane holds a mode switcher after the header — ``Convert`` |
``Apply Preset`` | ``Scan Jobs``, persisted in the ``queue_mode``
setting — and one body per mode:

- **Convert** is the batch-conversion UI this pane always had,
  unchanged: every queued file runs through every checked adapter;
- **Apply Preset** saves every TIFF in its list with a preset from
  ``presets.list_presets`` (ops MERGED — decision D7) or with a whole
  recipe file picked through ``Settings File…`` (``replace_all=True``,
  decision D7). Files that are not TIFF appear in the list as
  ``Not a TIFF — skipped``. The apply runs
  ``edit_io.apply_preset_to_files`` on a daemon thread with an honest
  stop between files and per-file progress;
- **Scan Jobs** hosts :class:`studio.ui.scan_jobs_view.ScanJobsView`
  on the shared :class:`studio.jobs.JobQueue`.

Every mode honours the Escape seam of ``window._on_action_cancel``:
:meth:`QueuePage.request_stop` is the one stop for the pane (a plain
flag the workers check between items — a conversion or file already
running finishes — plus the scan-jobs view's own thread-safe flag),
and ``_running`` is true while ANY mode works. Every widget update
from a worker thread goes through ``GLib.idle_add``.

Issue: https://github.com/NRC2021/densilume/issues/103

Run from the repo root:

    python3 -m unittest tests.test_queue_page -v
"""

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, Gtk, GLib, Gio

import os
import threading
from pathlib import Path

from .. import edit_io, presets, recipe
from ..adapters import get_all_adapters, new_output_dir
from ..adapters.recovery import run_with_recovery
from .recovery_options import make_recovery_group
from .plain_text import plain_row
from .scan_jobs_view import ScanJobsView

# --- the mode switcher (issue #103) --------------------------------------

#: The three modes of the pane; the first is the fallback.
MODE_CONVERT = "convert"
MODE_PRESET = "preset"
MODE_SCAN = "scan"
MODES = (MODE_CONVERT, MODE_PRESET, MODE_SCAN)

#: Switcher labels, in order (also the docs strings).
MODE_LABELS = {
    MODE_CONVERT: "Convert",
    MODE_PRESET: "Apply Preset",
    MODE_SCAN: "Scan Jobs",
}

# --- Apply Preset wording -----------------------------------------------

PRESET_STATUS_TEXT = 'Preset "{name}": {ok} of {total} files saved'
PRESET_STOPPED_TEXT = (
    "Stopped — {ok} of {total} files saved; the file already running finished"
)
NOT_TIFF_TEXT = "Not a TIFF — skipped"
SETTINGS_FILE_LABEL = "Settings File…"

#: Extensions the preset apply accepts; everything else is skipped.
_TIFF_SUFFIXES = (".tif", ".tiff")


def _set_accessible_label(widget, label):
    """Best-effort screen-reader label for a widget (issue #8).

    update_property is the GTK4 way to announce a control, but
    PyGObject builds vary, so a failure is ignored rather than fatal.
    """
    try:
        widget.update_property([Gtk.AccessibleProperty.LABEL], [label])
    except Exception:
        pass


def _notify(widget, title):
    """Raise a toast on the main window's overlay (issue #56).

    The overlay lives on ``StudioWindow`` (issue #14); pages reach it
    through their toplevel. Test roots without the overlay are a
    silent no-op.
    """
    root = widget.get_ancestor(Gtk.Window)
    if root is not None and hasattr(root, "_show_toast"):
        root._show_toast(title)


class QueuePage(Gtk.Box):
    """Queue pane: Convert, Apply Preset and Scan Jobs (issue #103).

    Built as ``QueuePage(settings, job_queue)`` — the main window
    passes its shared :class:`studio.jobs.JobQueue` as ``job_queue``
    (the Scan Jobs mode runs it; a missing queue falls back to the
    view's private one). The contract every mode keeps: ``_running``
    is true while the pane works and :meth:`request_stop` stops it
    honestly — between conversions, between files, between exposures.
    """

    def __init__(self, settings=None, job_queue=None):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=16)
        self.set_margin_top(24)
        self.set_margin_bottom(24)
        self.set_margin_start(24)
        self.set_margin_end(24)

        self._settings = settings
        self._loading = False  # suppress save-on-restore
        self._queue = []  # list of {"path": str, "status": str, "result": dict}
        self._running_own = False  # a Convert/Apply Preset batch runs
        self._stop_requested = False  # Escape sets this (issue #8)
        self._adapters = {}
        # Apply Preset mode (issue #103).
        self._preset_queue = []  # list of {"path", "tiff", "row"}
        self._preset_names = []
        self._preset_files = []  # each dropdown entry's own file (#304)
        self._scan_jobs_view = None
        self._job_queue = job_queue

        self._build_ui()
        self._populate_adapters()

    # --- the running flag (window._on_action_cancel's seam) ---------------

    @property
    def _running(self):
        """True while ANY mode works: a Convert/Apply Preset batch or
        the Scan Jobs batch (issue #103). ``window._on_action_cancel``
        reads this to know Escape has something to stop."""
        return self._running_own or bool(
            self._scan_jobs_view is not None and self._scan_jobs_view.is_running()
        )

    @_running.setter
    def _running(self, value):
        self._running_own = bool(value)

    def _build_ui(self):
        # --- Header ---
        header_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        self.append(header_box)

        title_icon = Gtk.Image.new_from_icon_name("view-list-symbolic")
        title_icon.add_css_class("page-title-icon")
        title_icon.set_pixel_size(24)
        header_box.append(title_icon)

        title = Gtk.Label(label="Queue")
        title.add_css_class("page-title")
        title.set_halign(Gtk.Align.START)
        header_box.append(title)

        # --- Mode switcher (issue #103) ---
        switcher_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        switcher_box.add_css_class("linked")
        switcher_box.set_halign(Gtk.Align.CENTER)
        self.append(switcher_box)

        self._mode_buttons = {}
        for mode in MODES:
            button = Gtk.ToggleButton(label=MODE_LABELS[mode])
            button.set_tooltip_text(f"Switch to {MODE_LABELS[mode]}")
            _set_accessible_label(button, f"Switch to {MODE_LABELS[mode]}")
            if self._mode_buttons:
                button.set_group(self._mode_buttons[MODE_CONVERT])
            button.connect("toggled", self._on_mode_toggled, mode)
            switcher_box.append(button)
            self._mode_buttons[mode] = button

        # --- One body per mode ---
        self._mode_stack = Gtk.Stack()
        self._mode_stack.set_vexpand(True)
        self._mode_stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.append(self._mode_stack)

        convert_body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16)
        self._mode_stack.add_named(convert_body, MODE_CONVERT)
        self._build_convert_body(convert_body)

        preset_body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16)
        self._mode_stack.add_named(preset_body, MODE_PRESET)
        self._build_preset_body(preset_body)

        self._scan_jobs_view = ScanJobsView(
            settings=self._settings, job_queue=self._job_queue
        )
        self._mode_stack.add_named(self._scan_jobs_view, MODE_SCAN)

        self._restore_mode()

    def _build_convert_body(self, body):
        """Today's batch-conversion body, unchanged (issue #103).

        Same widgets, same order, same strings and handlers as before
        the mode switcher existed — it just lives in the Convert page
        of the mode stack now.
        """
        # --- File management ---
        file_frame = Adw.PreferencesGroup(
            title="Scan Files",
            description="Every queued file runs through every checked adapter.",
        )
        body.append(file_frame)

        add_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        add_box.set_margin_top(4)
        add_box.set_margin_bottom(4)

        add_button = Gtk.Button(label="Add Files…")
        add_button.set_tooltip_text("Add scan files to the queue")
        add_button.connect("clicked", self._on_add_files)
        add_box.append(add_button)

        clear_button = Gtk.Button(label="Clear Queue")
        clear_button.set_tooltip_text("Remove all files from the queue")
        clear_button.connect("clicked", self._on_clear)
        add_box.append(clear_button)

        add_row = Adw.ActionRow(title="Batch files")
        add_row.set_activatable(False)
        add_box.set_valign(Gtk.Align.CENTER)
        add_row.add_suffix(add_box)
        file_frame.add(add_row)

        # --- File list, with a friendly empty state ---
        self._list_stack = Gtk.Stack()
        self._list_stack.set_vexpand(True)
        self._list_stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)

        self._empty_page = Adw.StatusPage(
            icon_name="view-list-symbolic",
            title="Queue is empty",
            description=(
                "Add scan files to batch-convert them all in one go."
            ),
        )
        self._list_stack.add_named(self._empty_page, "empty")

        scrolled = Gtk.ScrolledWindow()
        scrolled.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scrolled.set_min_content_height(200)
        self._list_stack.add_named(scrolled, "list")
        body.append(self._list_stack)

        self._file_list = Gtk.ListBox()
        self._file_list.add_css_class("boxed-list")
        scrolled.set_child(self._file_list)
        self._list_stack.set_visible_child_name("empty")

        # --- Adapter selection ---
        adapter_frame = Adw.PreferencesGroup(
            title="Adapters",
            description="Pick the converters every queued file runs through.",
        )
        body.append(adapter_frame)
        self._adapter_frame = adapter_frame
        self._adapter_checks = {}
        self._adapter_rows = {}  # name -> Adw.ActionRow (issue #176)

        # --- Recovery options (issue #2) ---
        self._recovery_group, self._get_recovery_options = make_recovery_group()
        body.append(self._recovery_group)

        # --- Controls ---
        controls_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        controls_box.set_halign(Gtk.Align.CENTER)
        controls_box.set_margin_top(8)
        body.append(controls_box)

        self._run_button = Gtk.Button(label="Run Queue")
        self._run_button.add_css_class("suggested-action")
        self._run_button.add_css_class("pill")
        self._run_button.set_size_request(200, 48)
        self._run_button.set_tooltip_text("Run the queue through the selected adapters")
        _set_accessible_label(self._run_button, "Run queue")
        self._run_button.connect("clicked", self._on_run)
        self._run_button.set_sensitive(False)
        controls_box.append(self._run_button)

        # --- Progress ---
        self._progress_label = Gtk.Label(label="")
        self._progress_label.set_halign(Gtk.Align.START)
        body.append(self._progress_label)

        self._progress_bar = Gtk.ProgressBar()
        self._progress_bar.set_visible(False)
        body.append(self._progress_bar)

    def _build_preset_body(self, body):
        """The Apply Preset body (issue #103, decision D7)."""
        # --- File management ---
        file_frame = Adw.PreferencesGroup(
            title="Preset Files",
            description=(
                "Apply a preset or a settings file to every TIFF in the list."
            ),
        )
        body.append(file_frame)

        add_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        add_box.set_margin_top(4)
        add_box.set_margin_bottom(4)

        self._preset_add_button = Gtk.Button(label="Add Files…")
        self._preset_add_button.set_tooltip_text(
            "Add scan files to the preset list"
        )
        self._preset_add_button.connect("clicked", self._on_preset_add_files)
        add_box.append(self._preset_add_button)

        self._preset_clear_button = Gtk.Button(label="Clear Queue")
        self._preset_clear_button.set_tooltip_text(
            "Remove all files from the preset list"
        )
        self._preset_clear_button.connect("clicked", self._on_preset_clear)
        add_box.append(self._preset_clear_button)

        add_row = Adw.ActionRow(title="Batch files")
        add_row.set_activatable(False)
        add_box.set_valign(Gtk.Align.CENTER)
        add_row.add_suffix(add_box)
        file_frame.add(add_row)

        # --- File list, with a friendly empty state ---
        self._preset_list_stack = Gtk.Stack()
        self._preset_list_stack.set_vexpand(True)
        self._preset_list_stack.set_transition_type(
            Gtk.StackTransitionType.CROSSFADE
        )

        self._preset_empty_page = Adw.StatusPage(
            icon_name="view-list-symbolic",
            title="Queue is empty",
            description="Add scan files to apply the preset to.",
        )
        self._preset_list_stack.add_named(self._preset_empty_page, "empty")

        scrolled = Gtk.ScrolledWindow()
        scrolled.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scrolled.set_min_content_height(200)
        self._preset_list_stack.add_named(scrolled, "list")
        body.append(self._preset_list_stack)

        self._preset_file_list = Gtk.ListBox()
        self._preset_file_list.add_css_class("boxed-list")
        scrolled.set_child(self._preset_file_list)
        self._preset_list_stack.set_visible_child_name("empty")

        # --- Preset picker (decision D7) ---
        picker_frame = Adw.PreferencesGroup(title="Preset")
        body.append(picker_frame)

        picker_row = Adw.ActionRow(title="Preset")
        picker_row.set_activatable(False)

        picker_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        picker_box.set_valign(Gtk.Align.CENTER)

        self._preset_dropdown = Gtk.DropDown.new_from_strings([])
        self._preset_dropdown.set_tooltip_text("The preset to apply")
        picker_box.append(self._preset_dropdown)

        self._preset_settings_button = Gtk.Button(label=SETTINGS_FILE_LABEL)
        self._preset_settings_button.set_tooltip_text(
            "Apply a whole recipe file to every TIFF in the list"
        )
        _set_accessible_label(
            self._preset_settings_button, "Apply a settings file"
        )
        self._preset_settings_button.connect(
            "clicked", self._on_settings_file
        )
        picker_box.append(self._preset_settings_button)

        picker_row.add_suffix(picker_box)
        picker_frame.add(picker_row)
        self._preset_body = body
        self._preset_body.connect("map", lambda *_args: self._refresh_preset_choices())

        # --- Controls ---
        controls_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        controls_box.set_halign(Gtk.Align.CENTER)
        controls_box.set_margin_top(8)
        body.append(controls_box)

        self._preset_apply_button = Gtk.Button(label="Apply Preset")
        self._preset_apply_button.add_css_class("suggested-action")
        self._preset_apply_button.add_css_class("pill")
        self._preset_apply_button.set_size_request(200, 48)
        self._preset_apply_button.set_tooltip_text(
            "Apply the selected preset to every TIFF in the list"
        )
        _set_accessible_label(self._preset_apply_button, "Apply preset")
        self._preset_apply_button.connect("clicked", self._on_apply_preset)
        controls_box.append(self._preset_apply_button)

        self._preset_stop_button = Gtk.Button(label="Stop")
        self._preset_stop_button.set_tooltip_text(
            "Stop after the file in progress (it finishes honestly)"
        )
        _set_accessible_label(self._preset_stop_button, "Stop applying")
        self._preset_stop_button.connect("clicked", self._on_preset_stop)
        controls_box.append(self._preset_stop_button)

        # --- Progress ---
        self._preset_progress_bar = Gtk.ProgressBar()
        self._preset_progress_bar.set_visible(False)
        body.append(self._preset_progress_bar)

        self._preset_summary_label = Gtk.Label(label="")
        self._preset_summary_label.set_halign(Gtk.Align.START)
        self._preset_summary_label.set_wrap(True)
        self._preset_summary_label.set_xalign(0.0)
        body.append(self._preset_summary_label)

        self._update_preset_controls()

    # --- the mode switcher ----------------------------------------------

    def _on_mode_toggled(self, button, mode):
        """One mode button armed: show its body and persist the mode."""
        if not button.get_active():
            return
        self._mode_stack.set_visible_child_name(mode)
        if not self._loading and self._settings is not None:
            self._settings.set("queue_mode", mode)

    def set_mode(self, mode):
        """Show ``mode`` (``convert``/``preset``/``scan``) and persist it.

        A mode outside :data:`MODES` falls back to ``convert``, the
        same fallback a corrupt ``queue_mode`` setting gets.
        """
        if mode not in self._mode_buttons:
            mode = MODE_CONVERT
        self._mode_buttons[mode].set_active(True)
        self._mode_stack.set_visible_child_name(mode)

    def get_mode(self):
        """The mode shown now, one of :data:`MODES`."""
        return self._mode_stack.get_visible_child_name()

    def _restore_mode(self):
        """Restore the persisted ``queue_mode`` setting (issue #103)."""
        saved = self._settings.get("queue_mode") if self._settings else None
        self._loading = True
        try:
            self.set_mode(saved if saved in MODES else MODE_CONVERT)
        finally:
            self._loading = False

    # --- Apply Preset: the file list ------------------------------------

    def _on_preset_add_files(self, button):
        """Open a file chooser to add files to the preset list."""
        dialog = Gtk.FileChooserNative(
            title="Choose scan files",
            action=Gtk.FileChooserAction.OPEN,
            select_multiple=True,
        )
        if self._settings is not None:
            folder = self._settings.get("last_input_dir")
            if folder and os.path.isdir(str(folder)):
                dialog.set_current_folder(Gio.File.new_for_path(str(folder)))
        filter_img = Gtk.FileFilter()
        filter_img.set_name("Image files")
        for ext in ["*.tiff", "*.tif", "*.ppm", "*.jpg", "*.jpeg", "*.png"]:
            filter_img.add_pattern(ext)
        dialog.add_filter(filter_img)
        dialog.connect("response", self._on_preset_files_chosen)
        dialog.show()

    def _on_preset_files_chosen(self, dialog, response):
        """Handle file selection for the preset list."""
        added = 0
        if response == Gtk.ResponseType.ACCEPT:
            files = dialog.get_files()
            for file in files:
                path = file.get_path()
                if path and Path(path).exists():
                    self._add_preset_file(path)
                    added += 1
                    if self._settings is not None:
                        self._settings.set(
                            "last_input_dir", str(Path(path).parent)
                        )
        dialog.destroy()
        if added:
            plural = "s" if added != 1 else ""
            _notify(self, f"Added {added} file{plural} to the queue")
        self._update_preset_controls()

    def _add_preset_file(self, path):
        """Add one file to the preset list (issue #103).

        TIFF files are queued for the apply; everything else appears
        in the list as ``Not a TIFF — skipped`` and is never passed to
        ``edit_io.apply_preset_to_files``.
        """
        tiff = Path(path).suffix.lower() in _TIFF_SUFFIXES
        entry = {"path": path, "tiff": tiff, "row": None}
        self._preset_queue.append(entry)

        row = plain_row(
            title=Path(path).name,
            subtitle=path if tiff else NOT_TIFF_TEXT,
        )
        row.set_activatable(False)
        entry["row"] = row
        self._preset_file_list.append(row)
        self._preset_list_stack.set_visible_child_name("list")
        self._update_preset_controls()

    def _on_preset_clear(self, button):
        """Clear all files from the preset list."""
        self._preset_queue.clear()
        child = self._preset_file_list.get_first_child()
        while child is not None:
            next_child = child.get_next_sibling()
            self._preset_file_list.remove(child)
            child = next_child
        self._preset_list_stack.set_visible_child_name("empty")
        self._update_preset_controls()

    # --- Apply Preset: the preset picker --------------------------------

    def _refresh_preset_choices(self):
        """Rebuild the preset dropdown from ``presets.list_presets``."""
        try:
            entries = presets.list_preset_entries(self._preset_directory())
        except (ValueError, OSError):
            entries = []
        self._preset_names = [entry["name"] for entry in entries]
        self._preset_files = [entry["file"] for entry in entries]
        # A preset saved by a newer version is listed with its mark (#304).
        self._preset_dropdown.set_model(
            Gtk.StringList.new([presets.preset_label(entry) for entry in entries])
        )
        self._update_preset_controls()

    def _preset_directory(self):
        """The presets directory (one seam, so tests never touch ~/.config)."""
        return presets.default_presets_dir()

    def _on_settings_file(self, button):
        """``Settings File…``: pick a recipe .json or sidecar (decision D7)."""
        dialog = Gtk.FileChooserNative(
            title="Choose a settings file",
            action=Gtk.FileChooserAction.OPEN,
            select_multiple=False,
        )
        filter_json = Gtk.FileFilter()
        filter_json.set_name("Recipe files")
        filter_json.add_pattern("*.json")
        dialog.add_filter(filter_json)
        dialog.connect("response", self._on_settings_file_chosen)
        dialog.show()

    def _on_settings_file_chosen(self, dialog, response):
        """Apply the chosen recipe file with ``replace_all=True`` (D7)."""
        path = None
        if response == Gtk.ResponseType.ACCEPT:
            file = dialog.get_file()
            if file is not None:
                path = file.get_path()
        dialog.destroy()
        if path:
            self.apply_settings_file(path)

    def _on_apply_preset(self, button):
        """``Apply Preset``: merge the selected preset (decision D7)."""
        index = self._preset_dropdown.get_selected()
        if 0 <= index < len(self._preset_names):
            self.apply_preset(
                self._preset_names[index], file=self._preset_files[index]
            )

    def _on_preset_stop(self, button):
        self.request_stop()

    def _update_preset_controls(self):
        """Apply/Settings File/Stop sensibility — one place, always honest."""
        running = self._running
        has_tiff = any(entry["tiff"] for entry in self._preset_queue)
        self._preset_apply_button.set_sensitive(
            has_tiff and bool(self._preset_names) and not running
        )
        self._preset_settings_button.set_sensitive(not running)
        self._preset_stop_button.set_sensitive(running)

    # --- Apply Preset: running ------------------------------------------

    def apply_preset(self, name, run_sync=False, file=None) -> list:
        """Merge preset ``name`` into every TIFF's saved settings and save.

        The preset's ops are MERGED into each file's saved settings
        (a partial merge adds or replaces, never removes; decision D7
        keeps ``replace_all`` off here). With ``run_sync=True`` everything
        runs inline and the result list is returned (tests use this);
        otherwise it runs on a worker thread and ``[]`` is returned.
        ``file`` is the chosen dropdown entry's own preset file (issue #304).
        """
        try:
            ops = presets.load_preset(
                self._preset_directory(), name, file=file
            )["ops"]
        except (ValueError, OSError) as exc:
            self._set_preset_summary(str(exc))
            return []
        return self._run_preset(
            str(name).strip(), ops, replace_all=False, run_sync=run_sync
        )

    def apply_settings_file(self, path, run_sync=False) -> list:
        """Apply a whole recipe file to every TIFF (``replace_all=True``).

        ``Settings File…`` (decision D7): a recipe ``.json`` or a
        sidecar applied as a whole recipe — the file's ops REPLACE
        each file's saved op set. Bad input never raises: the reason
        lands in the summary line. Same ``run_sync`` contract as
        :meth:`apply_preset`.
        """
        try:
            loaded = recipe.load(path)
        except recipe.NewerRecipeError:
            # Saved by a newer version: say so, like the Edit pane (#304).
            self._set_preset_summary(recipe.newer_file_note(Path(path).name))
            return []
        except (ValueError, OSError) as exc:
            self._set_preset_summary(str(exc))
            return []
        return self._run_preset(
            Path(path).name, loaded.ops, replace_all=True, run_sync=run_sync
        )

    def _run_preset(self, display, ops, replace_all, run_sync) -> list:
        """One apply batch over the list's TIFFs (issue #103).

        Runs ``edit_io.apply_preset_to_files`` with the stop flag and
        per-file progress. The stop is honest and lands between files
        (the file already running finishes); one file's failure is
        recorded and the rest continue. ``replace_all`` is the D7
        seam: False merges, True replaces.
        """
        if self._running:
            return []
        paths = [entry["path"] for entry in self._preset_queue if entry["tiff"]]
        if not paths:
            return []
        total = len(paths)
        self._stop_requested = False
        self._running = True
        self._preset_progress_bar.set_fraction(0.0)
        self._preset_progress_bar.set_visible(True)
        self._update_preset_controls()

        def progress(index, _total, _result):
            # The summary wording with the running counts while it works.
            GLib.idle_add(
                self._set_preset_progress,
                index,
                total,
                PRESET_STATUS_TEXT.format(name=display, ok=index, total=total),
            )

        def work():
            results = edit_io.apply_preset_to_files(
                paths,
                ops,
                stop_check=lambda: self._stop_requested,
                progress=progress,
                replace_all=replace_all,
            )
            if run_sync:
                self._finish_preset(display, results, total)
                return results
            GLib.idle_add(self._finish_preset, display, results, total)
            return None

        if run_sync:
            return work()
        threading.Thread(target=work, daemon=True).start()
        return []

    def _set_preset_progress(self, index, total, text):
        """Idle callback: one file landed."""
        self._preset_progress_bar.set_fraction(index / total if total else 1.0)
        self._set_preset_summary(text)
        return GLib.SOURCE_REMOVE

    def _set_preset_summary(self, text):
        """Set the summary line (idle callback and direct call)."""
        self._preset_summary_label.set_text(str(text))
        return GLib.SOURCE_REMOVE

    def _finish_preset(self, display, results, total):
        """Idle callback: the apply ended — honest summary (issue #103)."""
        ok = sum(1 for item in results if item.get("ok"))
        stopped = self._stop_requested and len(results) < total
        if stopped:
            summary = PRESET_STOPPED_TEXT.format(ok=ok, total=total)
        else:
            summary = PRESET_STATUS_TEXT.format(
                name=display, ok=ok, total=total
            )
        # Settings files this version could not read were kept (#144).
        self._set_preset_summary(summary + edit_io.batch_kept_part(results))
        self._running = False
        self._preset_progress_bar.set_visible(False)
        self._update_preset_controls()
        return GLib.SOURCE_REMOVE

    # --- Convert body: today's behaviour, unchanged ----------------------

    def _populate_adapters(self):
        """Create one checkbox per converter, in the "checking…" state.

        Availability is not asked here (issue #176): the window checks
        every converter once per startup on a worker thread and calls
        ``apply_adapter_availability``. Until then every checkbox is
        unticked and insensitive.
        """
        for adapter in get_all_adapters():
            name = adapter.name
            self._adapters[name] = adapter

            check = Gtk.CheckButton()
            check.set_active(False)
            check.set_sensitive(False)
            check.set_tooltip_text(adapter.description or name)

            row = Adw.ActionRow(
                title=adapter.description or name,
                subtitle=f"{name} (checking…)",
            )
            row.set_activatable(False)
            check.set_valign(Gtk.Align.CENTER)
            row.add_prefix(check)
            self._adapter_frame.add(row)
            self._adapter_checks[name] = check
            self._adapter_rows[name] = row
            check.connect("toggled", self._on_adapter_toggled)

    def get_adapters(self):
        """This pane's converter adapters, in row order."""
        return list(self._adapters.values())

    def apply_adapter_availability(self, availability):
        """Show which converters can run (issue #176). UI thread only.

        ``availability`` maps adapter name → bool; a name it lacks
        counts as unavailable. NegPy and darktable are ticked by
        default when available, then the saved selection (issue #3) is
        restored, guarded against re-saving.
        """
        saved = self._settings.get("queue_adapters") if self._settings else None
        self._loading = True
        try:
            for name, check in self._adapter_checks.items():
                available = bool(availability.get(name, False))
                self._adapter_rows[name].set_subtitle(
                    name + ("" if available else " (unavailable)")
                )
                check.set_sensitive(available)
                if saved and name in saved:
                    check.set_active(bool(saved[name]))
                else:
                    check.set_active(available and name in ("negpy", "darktable"))
        finally:
            self._loading = False
        self._update_run_state()

    def _on_adapter_toggled(self, check):
        """Persist the queue adapter selection and refresh the run state."""
        if not self._loading and self._settings is not None:
            self._settings.set(
                "queue_adapters",
                {
                    name: check.get_active()
                    for name, check in self._adapter_checks.items()
                },
            )
        self._update_run_state()

    def _on_add_files(self, button):
        """Open a file chooser to add multiple files to the queue."""
        dialog = Gtk.FileChooserNative(
            title="Choose scan files",
            action=Gtk.FileChooserAction.OPEN,
            select_multiple=True,
        )
        if self._settings is not None:
            folder = self._settings.get("last_input_dir")
            if folder and os.path.isdir(str(folder)):
                dialog.set_current_folder(Gio.File.new_for_path(str(folder)))
        filter_img = Gtk.FileFilter()
        filter_img.set_name("Image files")
        for ext in ["*.tiff", "*.tif", "*.ppm", "*.jpg", "*.jpeg", "*.png"]:
            filter_img.add_pattern(ext)
        dialog.add_filter(filter_img)
        dialog.connect("response", self._on_files_chosen)
        dialog.show()

    def _on_files_chosen(self, dialog, response):
        """Handle file selection."""
        added = 0
        if response == Gtk.ResponseType.ACCEPT:
            files = dialog.get_files()
            for file in files:
                path = file.get_path()
                if path and Path(path).exists():
                    self._add_to_queue(path)
                    added += 1
                    if self._settings is not None:
                        self._settings.set(
                            "last_input_dir", str(Path(path).parent)
                        )
        dialog.destroy()
        if added:
            plural = "s" if added != 1 else ""
            _notify(self, f"Added {added} file{plural} to the queue")
        self._update_run_state()

    def _add_to_queue(self, path):
        """Add a file to the queue and create a list row."""
        entry = {"path": path, "status": "pending", "result": None}
        self._queue.append(entry)

        row = plain_row(
            title=Path(path).name,
            subtitle=path,
        )
        row.set_activatable(False)

        status_icon = Gtk.Image.new_from_icon_name("content-loading-symbolic")
        row.add_prefix(status_icon)
        entry["row"] = row
        entry["icon"] = status_icon

        self._file_list.append(row)
        self._list_stack.set_visible_child_name("list")
        # Every caller — Add Files, Open With, a finished scan — leaves
        # Run Queue in step with the list (issue #213).
        self._update_run_state()

    def _on_clear(self, button):
        """Clear all files from the queue."""
        self._queue.clear()
        child = self._file_list.get_first_child()
        while child is not None:
            next_child = child.get_next_sibling()
            self._file_list.remove(child)
            child = next_child
        self._list_stack.set_visible_child_name("empty")
        self._update_run_state()

    def _get_selected_adapters(self):
        """Return names of selected adapters."""
        return [
            name
            for name, check in self._adapter_checks.items()
            if check.get_active()
        ]

    def _update_run_state(self):
        """Enable the run button if we have files and adapters."""
        has_files = len(self._queue) > 0
        has_adapters = any(c.get_active() for c in self._adapter_checks.values())
        self._run_button.set_sensitive(has_files and has_adapters and not self._running)

    def request_stop(self):
        """Ask a running queue to stop (Escape, issue #8).

        Sets the flag checked between conversions and between preset
        files, hides the progress bars and forwards to the scan-jobs
        view's own thread-safe flag — one stop for every mode. A
        conversion or file already in flight is not killed — it
        finishes; the stop takes effect before the next one.
        """
        self._stop_requested = True
        self._progress_bar.set_visible(False)
        self._preset_progress_bar.set_visible(False)
        if self._scan_jobs_view is not None:
            self._scan_jobs_view.request_stop()

    def _on_run(self, button):
        """Run all queued files through the selected adapters."""
        if self._running:
            return

        selected = self._get_selected_adapters()
        if not selected or not self._queue:
            return

        self._running = True
        self._run_button.set_sensitive(False)
        self._stop_requested = False
        self._progress_bar.set_visible(True)
        _notify(self, "Queue started")

        total_files = len(self._queue)
        total_jobs = total_files * len(selected)
        completed = 0

        for entry in self._queue:
            entry["status"] = "running"
            # Each run starts clean: the summary and the row detail
            # describe this run only, never an earlier one (issue #213).
            entry["result"] = {}
            self._show_entry_failures(entry, [])
            GLib.idle_add(self._update_entry_icon, entry, "running")

        recovery_options = self._get_recovery_options()

        def process_queue():
            nonlocal completed
            stopped = False
            for entry in self._queue:
                if self._stop_requested:
                    stopped = True
                    break
                input_path = entry["path"]
                input_dir = str(Path(input_path).parent)
                base_name = Path(input_path).stem

                for adapter_name in selected:
                    if self._stop_requested:
                        stopped = True
                        break
                    adapter = self._adapters[adapter_name]

                    GLib.idle_add(
                        self._set_progress_label,
                        f"Processing {Path(input_path).name} with {adapter_name}…",
                        completed / total_jobs,
                    )

                    try:
                        # Inside the try: a folder that can't be written
                        # is this file's error, and the queue carries on
                        # (issue #213). A fresh folder per run (<adapter>,
                        # <adapter>-2, …): converting a scan again never
                        # overwrites the earlier results (issue #212).
                        out_dir = new_output_dir(
                            os.path.join(input_dir, f"{base_name}_converted"),
                            adapter_name,
                        )
                        result = run_with_recovery(
                            adapter, input_path, out_dir, recovery_options
                        )
                        entry["result"] = entry.get("result") or {}
                        entry["result"][adapter_name] = {
                            "status": "pass" if result.exit_code == 0 else "fail",
                            "outputs": result.outputs,
                            "warnings": result.warnings,
                        }
                    except Exception as e:
                        entry["result"] = entry.get("result") or {}
                        entry["result"][adapter_name] = {
                            "status": "error",
                            "outputs": [],
                            "warnings": [str(e)],
                        }

                    completed += 1

                if stopped:
                    break
                # Only a file where nothing passed gets the error icon;
                # a partial pass keeps the check and its detail names
                # the converters that failed (issue #213).
                failed = [
                    name
                    for name, info in entry["result"].items()
                    if info["status"] != "pass"
                ]
                status = "done" if len(failed) < len(entry["result"]) else "error"
                entry["status"] = status
                GLib.idle_add(self._update_entry_icon, entry, status)
                GLib.idle_add(self._show_entry_failures, entry, failed)

            if stopped:
                # Escape stopped the queue: conversions already in
                # flight finished; the rest goes back to pending.
                self._reset_unfinished_entries()
                GLib.idle_add(self._queue_stopped, completed, total_jobs)
            else:
                GLib.idle_add(self._queue_complete, total_files, selected)

        def run_queue():
            """Thread body: the pane ALWAYS leaves "running" (issue #213).

            ``process_queue`` records each conversion's own failure; this
            catches anything else, so the run ends with an honest
            "Queue failed" summary instead of a pane stuck "running".
            """
            try:
                process_queue()
            except Exception as exc:  # belt and braces
                self._reset_unfinished_entries()
                GLib.idle_add(
                    self._queue_complete,
                    total_files,
                    selected,
                    f"{type(exc).__name__}: {exc}",
                )

        thread = threading.Thread(target=run_queue, daemon=True)
        thread.start()

    def _reset_unfinished_entries(self):
        """Worker thread: files the run never finished go back to pending."""
        for entry in self._queue:
            if entry["status"] == "running":
                entry["status"] = "pending"
                GLib.idle_add(self._update_entry_icon, entry, "pending")

    def _show_entry_failures(self, entry, failed):
        """A row's detail: its path, then the converters that failed.

        Plain text, never markup: a path with ``&`` or ``<`` would
        otherwise blank the row (issue #213, the same rule as #219's
        ``plain_row``). Markup is switched off before the text is set.
        """
        row = entry.get("row")
        if row is not None:
            detail = entry["path"]
            if failed:
                detail += " — failed: " + ", ".join(failed)
            row.set_use_markup(False)
            row.set_subtitle(detail)
        return GLib.SOURCE_REMOVE

    def _set_progress_label(self, text, fraction):
        """Update the progress label and bar (called from main thread)."""
        self._progress_label.set_text(text)
        self._progress_bar.set_fraction(fraction)
        return GLib.SOURCE_REMOVE

    def _update_entry_icon(self, entry, status):
        """Update the status icon for a queue entry."""
        icon_name = {
            "pending": "content-loading-symbolic",
            "running": "content-loading-symbolic",
            "done": "emblem-ok-symbolic",
            "error": "dialog-error-symbolic",
        }.get(status, "dialog-question-symbolic")

        if "icon" in entry and entry["icon"] is not None:
            entry["icon"].set_from_icon_name(icon_name)
        return GLib.SOURCE_REMOVE

    def _queue_complete(self, total_files, adapters_used, run_error=None):
        """Handle queue completion.

        ``run_error`` is set when the worker itself broke (issue #213):
        the summary then says so instead of claiming the queue completed.
        """
        self._running = False
        self._progress_bar.set_visible(False)
        self._update_run_state()

        if run_error is not None:
            self._progress_label.set_text(f"Queue failed — {run_error}")
            _notify(self, "Queue failed")
            return GLib.SOURCE_REMOVE

        # Count successes
        total_jobs = total_files * len(adapters_used)
        successes = sum(
            1
            for entry in self._queue
            for info in (entry.get("result") or {}).values()
            if info.get("status") == "pass"
        )

        self._progress_label.set_text(
            f"Queue complete: {successes}/{total_jobs} conversions succeeded"
        )
        _notify(self, f"Queue complete — {successes}/{total_jobs} conversions succeeded")
        return GLib.SOURCE_REMOVE

    def _queue_stopped(self, completed_jobs, total_jobs):
        """Handle a queue stopped via Escape (issue #8).

        The conversion already in flight finished; everything after
        it stayed pending. The queue can be edited and run again.
        """
        self._running = False
        self._progress_bar.set_visible(False)
        self._update_run_state()
        self._progress_label.set_text(
            f"Queue stopped — {completed_jobs}/{total_jobs} conversions ran"
        )
        _notify(self, "Queue stopped")
        return GLib.SOURCE_REMOVE
