"""Convert pane — run selectable converter adapters on a scan.

Shows available adapters with checkboxes, an input file selector,
and a convert button that runs each selected adapter in a background
thread, collecting results and stats.
"""

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

import os
import threading
from pathlib import Path

from gi.repository import Adw, Gtk, GLib, Gio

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


class ConvertPage(Gtk.Box):
    """Convert pane with adapter selection and batch execution."""

    def __init__(self, settings=None, **kwargs):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=16, **kwargs)
        self.set_margin_top(24)
        self.set_margin_bottom(24)
        self.set_margin_start(24)
        self.set_margin_end(24)

        self._settings = settings
        self._loading = False  # suppress save-on-restore
        self._adapters = {}
        self._adapter_rows = {}
        self._results = {}
        self._input_path = None
        self._converting = False
        self._stop_requested = False  # Escape sets this (issue #8)

        self._build_ui()
        self._populate_adapters()

    def _build_ui(self):
        # --- Header ---
        title_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        title = Gtk.Label()
        title.set_markup("<span size='x-large' weight='bold'>Convert</span>")
        title.set_halign(Gtk.Align.START)
        title_box.append(title)
        self.append(title_box)

        # --- Input file ---
        input_frame = Adw.PreferencesGroup(title="Input Scan")
        self.append(input_frame)

        self._input_row = Adw.ActionRow(
            title="No file selected",
            subtitle="Click to choose a TIFF scan, or scan from the Scan pane first",
        )
        self._input_row.set_activatable(True)
        self._input_row.set_tooltip_text("Choose the input TIFF scan (Ctrl+O)")
        self._input_row.connect("activated", self._on_choose_input)
        input_frame.add(self._input_row)

        self._input_clear = Gtk.Button(label="Clear")
        self._input_clear.set_valign(Gtk.Align.CENTER)
        self._input_clear.set_tooltip_text("Clear the selected input file")
        self._input_clear.connect("clicked", self._on_clear_input)
        self._input_row.add_suffix(self._input_clear)

        # --- Adapter selection ---
        adapter_frame = Adw.PreferencesGroup(title="Converter Adapters")
        self.append(adapter_frame)
        self._adapter_frame = adapter_frame

        # --- Recovery options (issue #2) ---
        self._recovery_group, self._get_recovery_options = make_recovery_group()
        self.append(self._recovery_group)

        # --- Convert button ---
        button_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        button_box.set_halign(Gtk.Align.CENTER)
        button_box.set_margin_top(8)
        self.append(button_box)

        self._convert_button = Gtk.Button(label="Convert")
        self._convert_button.add_css_class("suggested-action")
        self._convert_button.add_css_class("pill")
        self._convert_button.set_size_request(200, 48)
        self._convert_button.set_tooltip_text("Run the selected converter adapters")
        _set_accessible_label(self._convert_button, "Convert")
        self._convert_button.connect("clicked", self._on_convert)
        self._convert_button.set_sensitive(False)
        button_box.append(self._convert_button)

        # --- Progress ---
        self._progress_label = Gtk.Label()
        self._progress_label.set_halign(Gtk.Align.START)
        self.append(self._progress_label)

        self._progress_bar = Gtk.ProgressBar()
        self._progress_bar.set_visible(False)
        self.append(self._progress_bar)

        # --- Results ---
        results_frame = Adw.PreferencesGroup(title="Results")
        self.append(results_frame)
        self._results_frame = results_frame

    def _populate_adapters(self):
        """Discover available adapters and create checkbox rows."""
        for adapter in get_all_adapters():
            name = adapter.name
            available = adapter.is_available()
            self._adapters[name] = adapter

            check = Gtk.CheckButton()
            check.set_active(available)
            check.set_sensitive(available)
            check.set_tooltip_text(adapter.description or name)
            check.connect("toggled", self._on_adapter_toggled)

            row = Adw.ActionRow(
                title=adapter.description or name,
                subtitle=name + ("" if available else " (unavailable)"),
            )
            row.set_activatable(False)
            row.add_prefix(check)
            self._adapter_frame.add(row)
            self._adapter_rows[name] = {
                "row": row,
                "check": check,
                "available": available,
            }

        # Restore checkbox states (issue #3). The _loading guard keeps the
        # programmatic set_active() calls from counting as user changes.
        saved = self._settings.get("adapters") if self._settings else None
        if saved:
            self._loading = True
            try:
                for name, info in self._adapter_rows.items():
                    if name in saved and info["available"]:
                        info["check"].set_active(bool(saved[name]))
            finally:
                self._loading = False

    def set_input_path(self, path):
        """Set the input file path (called from the Scan pane)."""
        if path and Path(path).exists():
            self._input_path = path
            self._input_row.set_title(Path(path).name)
            self._input_row.set_subtitle(path)
            self._update_convert_state()
        else:
            self._on_clear_input(None)

    def request_stop(self):
        """Ask a running batch to stop (Escape, issue #8).

        Sets the flag checked between adapter launches and hides the
        progress bar. An adapter already in flight is not killed — it
        finishes; the stop takes effect before the next one.
        """
        self._stop_requested = True
        self._progress_bar.set_visible(False)

    def _on_choose_input(self, row):
        """Open a file chooser for the input scan."""
        dialog = Gtk.FileChooserNative(
            title="Choose a scan TIFF",
            action=Gtk.FileChooserAction.OPEN,
        )
        if self._settings is not None:
            folder = self._settings.get("last_input_dir")
            if folder and os.path.isdir(str(folder)):
                dialog.set_current_folder(Gio.File.new_for_path(str(folder)))
        filter_img = Gtk.FileFilter()
        filter_img.set_name("Image files")
        filter_img.add_pattern("*.tiff")
        filter_img.add_pattern("*.tif")
        filter_img.add_pattern("*.ppm")
        dialog.add_filter(filter_img)
        dialog.connect("response", self._on_input_chosen)
        dialog.show()

    def _on_input_chosen(self, dialog, response):
        """Handle input file selection."""
        if response == Gtk.ResponseType.ACCEPT:
            file = dialog.get_file()
            if file:
                path = file.get_path()
                # get_path() is None for non-local files (remote URIs);
                # remember the folder only when there is one.
                if path and self._settings is not None:
                    self._settings.set("last_input_dir", str(Path(path).parent))
                self.set_input_path(path)
        dialog.destroy()

    def _on_clear_input(self, button):
        """Clear the selected input file."""
        self._input_path = None
        self._input_row.set_title("No file selected")
        self._input_row.set_subtitle(
            "Click to choose a TIFF scan, or scan from the Scan pane first"
        )
        self._update_convert_state()

    def _on_adapter_toggled(self, check):
        """Update the convert button state when adapters are toggled."""
        if not self._loading and self._settings is not None:
            self._settings.set(
                "adapters",
                {
                    name: info["check"].get_active()
                    for name, info in self._adapter_rows.items()
                },
            )
        self._update_convert_state()

    def _update_convert_state(self):
        """Enable the convert button if we have input and adapters."""
        has_input = self._input_path is not None
        has_adapters = any(
            info["check"].get_active()
            for info in self._adapter_rows.values()
        )
        self._convert_button.set_sensitive(
            has_input and has_adapters and not self._converting
        )

    def _get_selected_adapters(self):
        """Return names of adapters whose checkboxes are active."""
        return [
            name
            for name, info in self._adapter_rows.items()
            if info["check"].get_active() and info["available"]
        ]

    def _on_convert(self, button):
        """Run all selected adapters on the input file."""
        if self._converting or not self._input_path:
            return

        selected = self._get_selected_adapters()
        if not selected:
            return

        self._converting = True
        self._convert_button.set_sensitive(False)
        self._results = {}
        self._stop_requested = False
        self._progress_bar.set_visible(True)
        self._progress_bar.set_fraction(0.0)

        # Output directory next to the input
        input_dir = str(Path(self._input_path).parent)
        base_name = Path(self._input_path).stem
        output_base = os.path.join(input_dir, f"{base_name}_converted")

        total = len(selected)
        ran = 0
        recovery_options = self._get_recovery_options()
        for i, name in enumerate(selected):
            if self._stop_requested:
                break
            self._progress_label.set_text(
                f"Converting with {name} ({i + 1}/{total})…"
            )
            adapter = self._adapters[name]
            out_dir = os.path.join(output_base, name)
            os.makedirs(out_dir, exist_ok=True)

            # Run in a thread to keep the GUI responsive
            def run_one(adapter=adapter, name=name, out_dir=out_dir, index=i,
                        options=recovery_options):
                try:
                    result = run_with_recovery(
                        adapter, self._input_path, out_dir, options
                    )
                    GLib.idle_add(self._adapter_done, name, result, index, total)
                except Exception as e:
                    GLib.idle_add(self._adapter_done, name, e, index, total)

            thread = threading.Thread(target=run_one, daemon=True)
            thread.start()
            ran += 1

        if self._stop_requested:
            # Escape stopped the batch: finish with the adapters
            # launched so far (threads already in flight still run to
            # completion) and restore the pane to a usable state.
            self._converting = False
            self._progress_label.set_text(f"Stopped — {ran}/{total} adapters ran")
            self._progress_bar.set_visible(False)
            self._update_convert_state()

    def _adapter_done(self, name, result, index, total):
        """Handle completion of one adapter conversion."""
        if isinstance(result, Exception):
            self._results[name] = {
                "status": "error",
                "message": str(result),
            }
        else:
            self._results[name] = {
                "status": "pass" if result.exit_code == 0 else "fail",
                "outputs": result.outputs,
                "stats": result.image_stats,
                "warnings": result.warnings,
                "duration": result.duration_seconds,
            }

        progress = (index + 1) / total
        self._progress_bar.set_fraction(progress)

        self._add_result_row(name, self._results[name])

        if index + 1 >= total:
            self._converting = False
            self._progress_label.set_text(
                f"Done — {sum(1 for r in self._results.values() if r['status'] == 'pass')}"
                f"/{total} adapters succeeded"
            )
            self._progress_bar.set_visible(False)
            self._update_convert_state()

            # Notify the Compare pane
            root = self.get_ancestor(Gtk.Window)
            if root and hasattr(root, "on_convert_complete"):
                root.on_convert_complete(self._results)

    def _add_result_row(self, name, info):
        """Add a result row to the Results group."""
        status = info["status"]
        icon = {
            "pass": "emblem-ok-symbolic",
            "fail": "dialog-warning-symbolic",
            "error": "dialog-error-symbolic",
        }.get(status, "dialog-question-symbolic")

        if status == "pass":
            outputs = info.get("outputs", [])
            duration = info.get("duration", 0)
            subtitle = f"{len(outputs)} file(s) in {duration:.1f}s"
            if info.get("warnings"):
                subtitle += f" | {len(info['warnings'])} warning(s)"
        elif status == "error":
            subtitle = info.get("message", "unknown error")[:160]
        else:
            # Fail rows end with the actionable suggestion appended by
            # run_with_recovery(); 160 chars keeps it readable.
            subtitle = "; ".join(info.get("warnings", []))[:160]

        row = Adw.ActionRow(title=name, subtitle=subtitle)
        row.set_activatable(False)
        status_icon = Gtk.Image.new_from_icon_name(icon)
        row.add_prefix(status_icon)
        self._results_frame.add(row)
