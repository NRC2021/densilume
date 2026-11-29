"""Export pane — archive a chosen positive with its original scan.

Shows the ready-for-export items (from the last conversion), lets the
user pick an output directory, and writes the original + chosen
positive + JSON manifest + contact sheet.
"""

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, Gtk, GLib, Gio

import os
import json
import threading
from pathlib import Path
from datetime import datetime


class ExportPage(Gtk.Box):
    """Export pane for archiving conversion results."""

    def __init__(self, settings=None, **kwargs):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=16, **kwargs)
        self.set_margin_top(24)
        self.set_margin_bottom(24)
        self.set_margin_start(24)
        self.set_margin_end(24)

        self._settings = settings
        self._original_path = None
        self._selected_output = None
        self._adapter_results = None
        self._exporting = False

        self._build_ui()
        self._apply_settings()

    def _build_ui(self):
        # --- Header ---
        title = Gtk.Label()
        title.set_markup("<span size='x-large' weight='bold'>Export</span>")
        title.set_halign(Gtk.Align.START)
        self.append(title)

        # --- Export summary ---
        summary_frame = Adw.PreferencesGroup(title="Ready for Export")
        self.append(summary_frame)
        self._summary_frame = summary_frame

        self._summary_row = Adw.ActionRow(
            title="Nothing to export yet",
            subtitle="Run a scan and conversion from the Scan and Convert panes first",
        )
        self._summary_row.set_activatable(False)
        summary_frame.add(self._summary_row)

        # --- Output directory ---
        output_frame = Adw.PreferencesGroup(title="Output Directory")
        self.append(output_frame)

        self._output_row = Adw.ActionRow(
            title="Choose destination…",
            subtitle="Click to select where the archive will be written",
        )
        self._output_row.set_activatable(True)
        self._output_row.connect("activated", self._on_choose_dir)
        output_frame.add(self._output_row)

        self._output_label = Gtk.Label(label="Not selected")
        self._output_label.add_css_class("dim-label")
        self._output_row.add_suffix(self._output_label)

        # --- Options ---
        options_frame = Adw.PreferencesGroup(title="Options")
        self.append(options_frame)

        # Restored state first, then signal connections, so programmatic
        # set_active/set_value calls don't count as user changes.
        self._contact_sheet_check = Gtk.CheckButton(label="Generate contact sheet")
        self._contact_sheet_check.set_active(
            bool(self._settings.get("contact_sheet", True))
            if self._settings
            else True
        )
        contact_row = Adw.ActionRow(title="Contact Sheet")
        contact_row.set_activatable(False)
        contact_row.add_prefix(self._contact_sheet_check)
        options_frame.add(contact_row)
        self._contact_sheet_check.connect("toggled", self._on_contact_sheet_toggled)

        # JPEG quality for the contact sheet (issue #3).
        self._quality_spin = Gtk.SpinButton.new_with_range(1, 100, 1)
        self._quality_spin.set_value(
            int(self._settings.get("jpeg_quality", 95)) if self._settings else 95
        )
        self._quality_spin.set_valign(Gtk.Align.CENTER)
        quality_row = Adw.ActionRow(
            title="JPEG Quality",
            subtitle="Compression quality for the contact sheet (1–100)",
        )
        quality_row.set_activatable(False)
        quality_row.add_suffix(self._quality_spin)
        options_frame.add(quality_row)
        self._quality_spin.connect("value-changed", self._on_quality_changed)

        # --- Export button ---
        button_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        button_box.set_halign(Gtk.Align.CENTER)
        button_box.set_margin_top(8)
        self.append(button_box)

        self._export_button = Gtk.Button(label="Export Archive")
        self._export_button.add_css_class("suggested-action")
        self._export_button.add_css_class("pill")
        self._export_button.set_size_request(200, 48)
        self._export_button.connect("clicked", self._on_export)
        self._export_button.set_sensitive(False)
        button_box.append(self._export_button)

        # --- Status ---
        self._status_label = Gtk.Label()
        self._status_label.set_wrap(True)
        self.append(self._status_label)

        self._progress_bar = Gtk.ProgressBar()
        self._progress_bar.set_visible(False)
        self.append(self._progress_bar)

    def set_export_data(self, original_path, selected_output, adapter_results):
        """Called from the window when conversion results are available.

        Args:
            original_path: Path to the original scan TIFF.
            selected_output: Path to the chosen positive to export.
            adapter_results: Dict of adapter results from the Convert page.
        """
        self._original_path = original_path
        self._selected_output = selected_output
        self._adapter_results = adapter_results

        if selected_output:
            self._summary_row.set_title("Ready to export")
            size_kb = Path(selected_output).stat().st_size // 1024 if Path(selected_output).exists() else 0
            self._summary_row.set_subtitle(
                f"Selected: {Path(selected_output).name} "
                f"({size_kb // 1024} MiB) from "
                f"{Path(original_path).name if original_path else 'unknown source'}"
            )
        else:
            self._summary_row.set_title("No positive selected")
            self._summary_row.set_subtitle(
                "Select an output in the Compare pane first"
            )
        self._update_export_state()

    def _apply_settings(self):
        """Restore the remembered output directory (issue #3)."""
        if self._settings is None:
            return
        folder = self._settings.get("last_output_dir")
        if folder and os.path.isdir(str(folder)):
            self._output_dir = str(folder)
            self._output_label.set_text(str(folder))

    def _on_contact_sheet_toggled(self, check):
        """Persist the contact-sheet preference."""
        if self._settings is not None:
            self._settings.set("contact_sheet", check.get_active())

    def _on_quality_changed(self, spin):
        """Persist the JPEG quality preference."""
        if self._settings is not None:
            self._settings.set("jpeg_quality", int(spin.get_value_as_int()))

    def _on_choose_dir(self, row):
        """Open a directory chooser for the export destination."""
        dialog = Gtk.FileChooserNative(
            title="Choose export destination",
            action=Gtk.FileChooserAction.SELECT_FOLDER,
        )
        if self._settings is not None:
            folder = self._settings.get("last_output_dir")
            if folder and os.path.isdir(str(folder)):
                dialog.set_current_folder(Gio.File.new_for_path(str(folder)))
        dialog.connect("response", self._on_dir_chosen)
        dialog.show()

    def _on_dir_chosen(self, dialog, response):
        """Handle directory chooser response."""
        if response == Gtk.ResponseType.ACCEPT:
            file = dialog.get_file()
            if file:
                path = file.get_path()
                self._output_dir = path
                self._output_label.set_text(path)
                if self._settings is not None:
                    self._settings.set("last_output_dir", str(path))
                self._update_export_state()
        dialog.destroy()

    def _update_export_state(self):
        """Enable the export button when we have everything we need."""
        has_output = getattr(self, "_output_dir", None) is not None
        has_data = self._selected_output is not None and self._original_path is not None
        self._export_button.set_sensitive(has_output and has_data and not self._exporting)

    def _on_export(self, button):
        """Run the export."""
        if self._exporting:
            return
        output_dir = getattr(self, "_output_dir", None)
        if not output_dir or not self._selected_output or not self._original_path:
            return

        self._exporting = True
        self._export_button.set_sensitive(False)
        self._status_label.set_text("Exporting…")
        self._progress_bar.set_visible(True)
        self._progress_bar.pulse()

        # Create a timestamped subdirectory
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        archive_dir = os.path.join(output_dir, f"pickle_negatives_{timestamp}")

        want_contact_sheet = self._contact_sheet_check.get_active()
        jpeg_quality = int(self._quality_spin.get_value_as_int())

        def do_export():
            try:
                from ..export import export_scan, generate_contact_sheet

                result = export_scan(
                    original_path=self._original_path,
                    selected_output_path=self._selected_output,
                    output_dir=archive_dir,
                    adapter_results=self._adapter_results or {},
                    options={"jpeg_quality": jpeg_quality},
                )

                if want_contact_sheet and result.get("success"):
                    # Collect all outputs for the contact sheet
                    all_outputs = [self._selected_output]
                    for info in (self._adapter_results or {}).values():
                        if isinstance(info, dict):
                            all_outputs.extend(info.get("outputs", []))
                    all_outputs = list(dict.fromkeys(
                        p for p in all_outputs if p and Path(p).exists()
                    ))
                    if len(all_outputs) > 1:
                        cs_path = os.path.join(archive_dir, "contact_sheet.jpg")
                        generate_contact_sheet(
                            all_outputs, cs_path, jpeg_quality=jpeg_quality
                        )

                GLib.idle_add(self._export_done, result)
            except ImportError:
                GLib.idle_add(
                    self._export_done,
                    {"success": False, "errors": ["Export module not yet available"]},
                )
            except Exception as e:
                GLib.idle_add(self._export_done, {"success": False, "errors": [str(e)]})

        thread = threading.Thread(target=do_export, daemon=True)
        thread.start()

    def _export_done(self, result):
        """Handle export completion."""
        self._exporting = False
        self._progress_bar.set_visible(False)
        self._export_button.set_sensitive(True)

        if result.get("success"):
            manifest = result.get("manifest_path", "")
            self._status_label.set_text(
                f"Export complete: {result.get('positive_path', '')}\n"
                f"Manifest: {manifest}"
            )
        else:
            errors = result.get("errors", ["unknown error"])
            self._status_label.set_text(
                f"Export failed: {'; '.join(errors)}"
            )
