"""Scan pane — 8-bit acquisition from the Epson V550.

Provides scanner detection, resolution/source/film-type controls,
and a scan button that writes a TIFF to a user-chosen location.
Capture is 8-bit (a verified limitation, ADR-0006); the Output Bit
Depth row (issue #35) offers honestly-labeled upconverted output
files via ``studio/depth.py``, and the "Preview & Select Frames…"
button opens the preview window (``studio/ui/preview_dialog.py``)
where each exposure of a film strip scans to its own file.
"""

import os
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, Gtk, GLib, Gio

from .. import depth
from ..acquire import (
    list_scanners,
    is_scanner_healthy,
    scan_8bit,
    ScannerNotReady,
    AcquisitionError,
)
from .preview_dialog import PreviewDialog


def _set_accessible_label(widget, label):
    """Best-effort screen-reader label for a widget (issue #8).

    update_property is the GTK4 way to announce a control, but
    PyGObject builds vary, so a failure is ignored rather than fatal.
    """
    try:
        widget.update_property([Gtk.AccessibleProperty.LABEL], [label])
    except Exception:
        pass


class ScanPage(Gtk.Box):
    """Scan pane with device detection and 8-bit scan controls."""

    def __init__(self, settings=None, **kwargs):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=16, **kwargs)
        self.set_margin_top(24)
        self.set_margin_bottom(24)
        self.set_margin_start(24)
        self.set_margin_end(24)

        self._settings = settings
        self._loading = False  # suppress save-on-restore
        self._scan_result = None
        self._scanner_ready = False  # last known scanner health
        self._preview_dialog = None  # open PreviewDialog, if any
        self._build_ui()
        self._apply_settings()

    def _build_ui(self):
        # --- Header ---
        title = Gtk.Label()
        title.set_markup("<span size='x-large' weight='bold'>Scan</span>")
        title.set_halign(Gtk.Align.START)
        self.append(title)

        # --- Scanner status ---
        status_frame = Adw.PreferencesGroup(title="Scanner Status")
        self._status_row = Adw.ActionRow(title="Checking…")
        status_frame.add(self._status_row)
        self._refresh_button = Gtk.Button(label="Refresh")
        self._refresh_button.connect("clicked", self._on_refresh)
        self._refresh_button.set_tooltip_text("Check again for a connected scanner")
        self._status_row.add_suffix(self._refresh_button)
        self.append(status_frame)

        # --- Scan settings ---
        settings_frame = Adw.PreferencesGroup(title="Scan Settings")
        self.append(settings_frame)

        # Resolution
        self._res_row = Adw.ComboRow(title="Resolution")
        res_model = Gtk.StringList()
        for r in ["400 dpi", "800 dpi", "1600 dpi", "3200 dpi"]:
            res_model.append(r)
        self._res_row.set_model(res_model)
        self._res_row.set_selected(0)
        self._res_row.set_tooltip_text("Scan resolution in dpi")
        self._res_row.connect("notify::selected", self._on_res_changed)
        settings_frame.add(self._res_row)

        # Source
        self._source_row = Adw.ComboRow(title="Source")
        source_model = Gtk.StringList()
        source_model.append("Flatbed")
        source_model.append("Transparency Unit")
        self._source_row.set_model(source_model)
        self._source_row.set_selected(0)
        self._source_row.set_tooltip_text("Scan source: flatbed glass or transparency unit")
        self._source_row.connect("notify::selected", self._on_source_changed)
        settings_frame.add(self._source_row)

        # Film type (only for TPU)
        self._film_row = Adw.ComboRow(title="Film Type")
        film_model = Gtk.StringList()
        film_model.append("Negative Film")
        film_model.append("Positive Film")
        self._film_row.set_model(film_model)
        self._film_row.set_selected(0)
        self._film_row.set_tooltip_text("Film type for the transparency unit")
        self._film_row.set_visible(False)  # hidden until TPU selected
        settings_frame.add(self._film_row)

        # Output bit depth (issue #35). Capture is 8-bit (verified
        # V550/epkowa limit); deeper outputs are upconverted after
        # the scan — the honest note is the row's subtitle.
        self._depth_row = Adw.ComboRow(title="Output Bit Depth")
        self._depth_ids = list(depth.available_depths())
        depth_model = Gtk.StringList()
        for depth_id in self._depth_ids:
            depth_model.append(depth.DEPTH_LABELS.get(depth_id, depth_id))
        self._depth_row.set_model(depth_model)
        self._depth_row.set_selected(0)
        self._depth_row.set_subtitle(depth.DEPTH_NOTE)
        self._depth_row.set_tooltip_text(
            "Bit depth of the OUTPUT file — capture is 8-bit; deeper "
            "files are upconverted after the scan"
        )
        self._depth_row.connect("notify::selected", self._on_depth_changed)
        settings_frame.add(self._depth_row)

        # --- Output ---
        output_frame = Adw.PreferencesGroup(title="Output")
        self.append(output_frame)

        self._output_row = Adw.ActionRow(
            title="Save to…",
            subtitle="Click to choose output location",
        )
        self._output_row.set_activatable(True)
        self._output_row.set_tooltip_text("Choose where the scan file is saved")
        self._output_row.connect("activated", self._on_choose_output)
        output_frame.add(self._output_row)

        self._output_path_label = Gtk.Label(label="/tmp/pickle_negatives_scan.tiff")
        self._output_path_label.add_css_class("dim-label")
        self._output_path_label.set_wrap(True)
        self._output_row.add_suffix(self._output_path_label)

        # --- Scan button ---
        button_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        button_box.set_halign(Gtk.Align.CENTER)
        self.append(button_box)

        self._scan_button = Gtk.Button(label="Start Scan")
        self._scan_button.add_css_class("suggested-action")
        self._scan_button.add_css_class("pill")
        self._scan_button.set_size_request(200, 48)
        self._scan_button.set_tooltip_text("Start an 8-bit scan (Ctrl+S)")
        _set_accessible_label(self._scan_button, "Start scan")
        self._scan_button.connect("clicked", self._on_scan)
        button_box.append(self._scan_button)

        # Preview window (issue #35): selectable auto-detected frames,
        # each scanning to its own file.
        self._preview_button = Gtk.Button(label="Preview & Select Frames…")
        self._preview_button.add_css_class("secondary")
        self._preview_button.add_css_class("pill")
        self._preview_button.set_tooltip_text(
            "Open the preview window: scan a preview, auto-detect the "
            "frames (exposures) of a film strip, and scan each selected "
            "frame to its own file"
        )
        _set_accessible_label(self._preview_button, "Preview and select frames")
        self._preview_button.connect("clicked", self._on_preview)
        self._preview_button.set_sensitive(False)  # until a healthy scanner
        button_box.append(self._preview_button)

        # --- Status area ---
        self._status_label = Gtk.Label()
        self._status_label.set_wrap(True)
        self.append(self._status_label)

        self._progress_bar = Gtk.ProgressBar()
        self._progress_bar.set_visible(False)
        self.append(self._progress_bar)

        # Initial device check
        GLib.idle_add(self._check_scanner)

    def _check_scanner(self):
        """Check scanner availability and update the status row."""
        scanners = list_scanners()
        healthy = is_scanner_healthy()
        self._scanner_ready = bool(healthy)

        if healthy:
            v550 = [s for s in scanners if "V550" in s.model][0]
            self._status_row.set_title(f"Epson Perfection V550 — Ready")
            self._status_row.set_subtitle(f"Device: {v550.device_name}")
            self._scan_button.set_sensitive(True)
            self._preview_button.set_sensitive(True)
            self._status_label.set_text("")
        elif scanners:
            self._status_row.set_title("Scanner detected but not ready")
            self._status_row.set_subtitle(
                "Power-cycle the scanner and wait for a solid green light, "
                "then click Refresh."
            )
            self._scan_button.set_sensitive(False)
            self._preview_button.set_sensitive(False)
        else:
            self._status_row.set_title("No scanner detected")
            self._status_row.set_subtitle(
                "Connect the V550, power it on, and click Refresh."
            )
            self._scan_button.set_sensitive(False)
            self._preview_button.set_sensitive(False)
        return GLib.SOURCE_REMOVE

    def _on_refresh(self, button):
        """Handle the refresh button."""
        self._status_row.set_title("Checking…")
        self._status_row.set_subtitle("")
        GLib.idle_add(self._check_scanner)

    def _on_source_changed(self, row, param):
        """Show/hide the film type selector based on source."""
        selected = row.get_selected()
        is_tpu = selected == 1
        self._film_row.set_visible(is_tpu)
        if not self._loading and self._settings is not None:
            self._settings.set("source_index", int(selected))

    def _on_res_changed(self, row, param):
        """Persist the resolution preference when the user changes it."""
        if not self._loading and self._settings is not None:
            self._settings.set("resolution_index", int(row.get_selected()))

    def _on_depth_changed(self, row, param):
        """Persist the output-depth preference and track the depth id."""
        self._sync_depth_id()
        if not self._loading and self._settings is not None:
            self._settings.set("depth_index", int(row.get_selected()))

    def _sync_depth_id(self):
        """Keep ``self._depth_id`` pointing at the selected depth id."""
        index = int(self._depth_row.get_selected())
        if 0 <= index < len(self._depth_ids):
            self._depth_id = self._depth_ids[index]
        else:
            self._depth_id = "8"

    def _apply_settings(self):
        """Restore resolution/source/depth from the settings store (issue #3)."""
        if self._settings is None:
            self._sync_depth_id()
            return
        self._loading = True
        try:
            res = self._settings.get("resolution_index", 0)
            self._res_row.set_selected(min(max(int(res or 0), 0), 3))
            self._source_row.set_selected(
                1 if self._settings.get("source_index", 0) == 1 else 0
            )
            depth_index = int(self._settings.get("depth_index", 0) or 0)
            depth_index = min(max(depth_index, 0), len(self._depth_ids) - 1)
            self._depth_row.set_selected(depth_index)
        finally:
            self._loading = False
        self._sync_depth_id()

    def _remembered_folder(self, key):
        """A folder to open choosers at, if the setting points at a real dir."""
        if self._settings is None:
            return None
        folder = self._settings.get(key)
        return folder if folder and os.path.isdir(str(folder)) else None

    def _on_choose_output(self, row):
        """Open a file chooser for the output path."""
        dialog = Gtk.FileChooserNative(
            title="Choose scan output location",
            action=Gtk.FileChooserAction.SAVE,
        )
        dialog.set_current_name("pickle_negatives_scan.tiff")
        folder = self._remembered_folder("last_output_dir")
        if folder:
            dialog.set_current_folder(Gio.File.new_for_path(str(folder)))

        filter_tiff = Gtk.FileFilter()
        filter_tiff.set_name("TIFF files")
        filter_tiff.add_pattern("*.tiff")
        filter_tiff.add_pattern("*.tif")
        dialog.add_filter(filter_tiff)

        dialog.connect("response", self._on_output_chosen)
        dialog.show()

    def _on_output_chosen(self, dialog, response):
        """Handle the output file chooser response."""
        if response == Gtk.ResponseType.ACCEPT:
            file = dialog.get_file()
            if file:
                path = file.get_path()
                self._output_path_label.set_text(path)
                self._output_path = path
                if self._settings is not None:
                    self._settings.set("last_output_dir", str(Path(path).parent))
        dialog.destroy()

    def _on_scan(self, button):
        """Start the 8-bit scan (plus optional depth conversion)."""
        self._scan_button.set_sensitive(False)
        self._preview_button.set_sensitive(False)
        self._status_label.set_text("Scanning…")
        self._progress_bar.set_visible(True)
        self._progress_bar.pulse()

        # Parse settings
        res_map = {0: 400, 1: 800, 2: 1600, 3: 3200}
        resolution = res_map.get(self._res_row.get_selected(), 400)

        source = "Transparency Unit" if self._source_row.get_selected() == 1 else "Flatbed"
        film_type = None
        if source == "Transparency Unit":
            film_type = "Negative Film" if self._film_row.get_selected() == 0 else "Positive Film"

        chosen = getattr(self, "_output_path", "/tmp/pickle_negatives_scan.tiff")
        depth_id = getattr(self, "_depth_id", "8")

        if depth_id == "8":
            # Exactly the legacy behavior: the scan writes straight
            # to the user-chosen path, no conversion step.
            capture_path = chosen
        else:
            # The 8-bit capture is preserved on disk under a
            # _capture8 name; the deep file takes the chosen path.
            chosen_path = Path(chosen)
            capture_path = str(
                chosen_path.parent / f"{chosen_path.stem}_capture8.tiff"
            )

        # Run in a background thread so the GUI doesn't freeze
        import threading

        def do_scan():
            try:
                result = scan_8bit(
                    output_path=capture_path,
                    resolution=resolution,
                    source=source,
                    film_type=film_type,
                    timeout=600,
                )
                if depth_id == "8":
                    GLib.idle_add(self._scan_complete, result)
                else:
                    # Conversion never runs on the UI thread and
                    # convert_depth never raises.
                    conversion = depth.convert_depth(
                        capture_path, chosen, depth_id
                    )
                    GLib.idle_add(
                        self._depth_scan_complete, result, conversion
                    )
            except (ScannerNotReady, AcquisitionError) as e:
                GLib.idle_add(self._scan_error, str(e))

        thread = threading.Thread(target=do_scan, daemon=True)
        thread.start()

    def _scan_complete(self, result):
        """Handle a successful scan (depth "8" — today's behavior)."""
        self._progress_bar.set_visible(False)
        self._scan_button.set_sensitive(self._scanner_ready)
        self._preview_button.set_sensitive(self._scanner_ready)
        size_mb = result.get("file_size", 0) / (1024 * 1024)
        self._status_label.set_text(
            f"Scan complete: {result['output_path']} "
            f"({size_mb:.1f} MiB in {result['duration']:.1f}s)"
        )
        self._scan_result = result

        # Store the path for the Convert pane
        self._last_scan_path = result["output_path"]

        # Notify other panes
        root = self.get_ancestor(Gtk.Window)
        if root and hasattr(root, "on_scan_complete"):
            root.on_scan_complete(result["output_path"])

    def _depth_scan_complete(self, result, conversion):
        """Handle a scan whose output depth needed conversion (issue #35).

        The capture stays untouched on disk at its ``_capture8`` path;
        the deep file sits at the user-chosen path. A failed
        conversion is honest: the 8-bit capture is still available
        and nothing crashes.
        """
        chosen = conversion.get("output_path")
        capture_path = result.get("output_path")
        self._progress_bar.set_visible(False)
        self._scan_button.set_sensitive(self._scanner_ready)
        self._preview_button.set_sensitive(self._scanner_ready)
        size_mb = result.get("file_size", 0) / (1024 * 1024)

        if conversion.get("success"):
            bits = conversion.get("bits_per_sample")
            bits_text = (
                " × ".join(str(b) for b in bits) if isinstance(bits, list) else str(bits)
            )
            self._status_label.set_text(
                f"Scan complete: {chosen} ({bits_text}-bit, upconverted) — "
                f"8-bit capture preserved at {capture_path} "
                f"({size_mb:.1f} MiB in {result['duration']:.1f}s)"
            )
            self._scan_result = result
            self._last_scan_path = chosen

            root = self.get_ancestor(Gtk.Window)
            if root and hasattr(root, "on_scan_complete"):
                root.on_scan_complete(chosen)
        else:
            self._status_label.set_text(
                f"Scan captured (8-bit) at {capture_path}, but the depth "
                f"conversion failed: {conversion.get('error')} — the 8-bit "
                f"capture file is untouched and still available."
            )

    def _scan_error(self, error_msg):
        """Handle a scan failure."""
        self._progress_bar.set_visible(False)
        self._scan_button.set_sensitive(self._scanner_ready)
        self._preview_button.set_sensitive(self._scanner_ready)
        self._status_label.set_text(f"Scan failed: {error_msg}")

    # --- preview window (issue #35) ---------------------------------------

    def _on_preview(self, button):
        """Open the preview window with the current scan settings."""
        if self._preview_dialog is not None:
            self._preview_dialog.present()
            return

        res_map = {0: 400, 1: 800, 2: 1600, 3: 3200}
        resolution = res_map.get(self._res_row.get_selected(), 400)
        source = "Transparency Unit" if self._source_row.get_selected() == 1 else "Flatbed"
        film_type = None
        if source == "Transparency Unit":
            film_type = "Negative Film" if self._film_row.get_selected() == 0 else "Positive Film"

        dialog = PreviewDialog(
            settings=self._settings,
            scan_options={
                "resolution": resolution,
                "source": source,
                "film_type": film_type,
                "depth_id": getattr(self, "_depth_id", "8"),
                "output_path": getattr(self, "_output_path", "/tmp/pickle_negatives_scan.tiff"),
            },
        )
        root = self.get_ancestor(Gtk.Window)
        if root is not None:
            dialog.set_transient_for(root)
        dialog.connect("close-request", self._on_preview_close_request)
        dialog.connect("unrealize", self._on_preview_unrealized)

        # Single-scanner contract: while the preview window is open,
        # neither a plain scan nor a second preview can start.
        self._scan_button.set_sensitive(False)
        self._preview_button.set_sensitive(False)
        self._preview_dialog = dialog
        dialog.present()

    def _on_preview_close_request(self, dialog):
        """The preview window is closing: forget it, restore controls."""
        if self._preview_dialog is dialog:
            self._preview_dialog = None
        self._restore_scan_buttons()
        return False  # allow the close to proceed

    def _on_preview_unrealized(self, dialog):
        """Belt and braces for close paths that skip close-request."""
        if self._preview_dialog is dialog:
            self._preview_dialog = None
        self._restore_scan_buttons()

    def _restore_scan_buttons(self):
        """Re-enable scan controls per the last known scanner health."""
        self._scan_button.set_sensitive(self._scanner_ready)
        self._preview_button.set_sensitive(self._scanner_ready)
