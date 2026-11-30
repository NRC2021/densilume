"""Queue pane — batch conversion of multiple scan files.

Lets the user add multiple scan files, select adapters, and run
all conversions sequentially with progress feedback.
"""

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, Gtk, GLib, Gio

import os
import threading
from pathlib import Path

from ..adapters import get_all_adapters
from ..adapters.recovery import run_with_recovery
from .recovery_options import make_recovery_group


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
    """Queue pane for batch processing multiple scans."""

    def __init__(self, settings=None, **kwargs):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=16, **kwargs)
        self.set_margin_top(24)
        self.set_margin_bottom(24)
        self.set_margin_start(24)
        self.set_margin_end(24)

        self._settings = settings
        self._loading = False  # suppress save-on-restore
        self._queue = []  # list of {"path": str, "status": str, "result": dict}
        self._running = False
        self._stop_requested = False  # Escape sets this (issue #8)
        self._adapters = {}

        self._build_ui()
        self._populate_adapters()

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

        # --- File management ---
        file_frame = Adw.PreferencesGroup(
            title="Scan Files",
            description="Every queued file runs through every checked adapter.",
        )
        self.append(file_frame)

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
        self.append(self._list_stack)

        self._file_list = Gtk.ListBox()
        self._file_list.add_css_class("boxed-list")
        scrolled.set_child(self._file_list)
        self._list_stack.set_visible_child_name("empty")

        # --- Adapter selection ---
        adapter_frame = Adw.PreferencesGroup(
            title="Adapters",
            description="Pick the converters every queued file runs through.",
        )
        self.append(adapter_frame)
        self._adapter_frame = adapter_frame
        self._adapter_checks = {}

        # --- Recovery options (issue #2) ---
        self._recovery_group, self._get_recovery_options = make_recovery_group()
        self.append(self._recovery_group)

        # --- Controls ---
        controls_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        controls_box.set_halign(Gtk.Align.CENTER)
        controls_box.set_margin_top(8)
        self.append(controls_box)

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
        self.append(self._progress_label)

        self._progress_bar = Gtk.ProgressBar()
        self._progress_bar.set_visible(False)
        self.append(self._progress_bar)

    def _populate_adapters(self):
        """Create checkboxes for each available adapter."""
        for adapter in get_all_adapters():
            name = adapter.name
            available = adapter.is_available()
            self._adapters[name] = adapter

            check = Gtk.CheckButton()
            check.set_active(available and name in ("negpy", "darktable"))
            check.set_sensitive(available)
            check.set_tooltip_text(adapter.description or name)

            row = Adw.ActionRow(
                title=adapter.description or name,
                subtitle=name + ("" if available else " (unavailable)"),
            )
            row.set_activatable(False)
            check.set_valign(Gtk.Align.CENTER)
            row.add_prefix(check)
            self._adapter_frame.add(row)
            self._adapter_checks[name] = check
            check.connect("toggled", self._on_adapter_toggled)

        # Restore checkbox states (issue #3), guarded against re-saving.
        saved = self._settings.get("queue_adapters") if self._settings else None
        if saved:
            self._loading = True
            try:
                for name, check in self._adapter_checks.items():
                    if name in saved:
                        check.set_active(bool(saved[name]))
            finally:
                self._loading = False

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

        row = Adw.ActionRow(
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

        Sets the flag checked between conversions and hides the
        progress bar. A conversion already in flight is not killed —
        it finishes; the stop takes effect before the next one.
        """
        self._stop_requested = True
        self._progress_bar.set_visible(False)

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
                    out_dir = os.path.join(
                        input_dir, f"{base_name}_converted", adapter_name
                    )
                    os.makedirs(out_dir, exist_ok=True)

                    GLib.idle_add(
                        self._set_progress_label,
                        f"Processing {Path(input_path).name} with {adapter_name}…",
                        completed / total_jobs,
                    )

                    try:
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
                entry["status"] = "done"
                GLib.idle_add(self._update_entry_icon, entry, "done")

            if stopped:
                # Escape stopped the queue: conversions already in
                # flight finished; the rest goes back to pending.
                for entry in self._queue:
                    if entry["status"] != "done":
                        entry["status"] = "pending"
                        GLib.idle_add(self._update_entry_icon, entry, "pending")
                GLib.idle_add(self._queue_stopped, completed, total_jobs)
            else:
                GLib.idle_add(self._queue_complete, total_files, selected)

        thread = threading.Thread(target=process_queue, daemon=True)
        thread.start()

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

    def _queue_complete(self, total_files, adapters_used):
        """Handle queue completion."""
        self._running = False
        self._progress_bar.set_visible(False)
        self._run_button.set_sensitive(True)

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
