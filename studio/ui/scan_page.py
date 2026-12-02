"""Scan pane — 8-bit acquisition from the Epson V550.

Provides scanner detection, resolution/source/film-type controls, and
a scan button that writes a TIFF to a user-chosen location. Capture is
8-bit (a verified limitation, ADR-0006); the Output Bit Depth row
(issue #35) offers honestly-labeled upconverted output files via
``studio/depth.py``.

The preview lives in the SEPARATE preview window (issue #55,
ADR-0009 — the owner chose "kinda like SilverFast but more user
friendly", amending ADR-0008's inline decision): pressing ``Preview``
(or Ctrl+P) runs ``acquire.preview_scan`` at the chosen quality —
Fast / Detailed (400 dpi) / Ultra (800 dpi) — and hands the result to
``studio/ui/preview_window.PreviewWindow`` (created once, reused),
where the owner draws/moves/resizes exposures, tunes per-exposure
settings, runs detection and scans each exposure to its own file
(``{stem}_exposureNN.tiff``). With a batch name set (issue #105) the
outputs instead land in a ``<name>/`` folder numbered
``<name>_001.tiff``, ``_002``, … — the counter continues across scans.
This page keeps Scanner Status, Scan Settings, Output and Start Scan.

Single-scanner contract: Start Scan, Preview and the preview window's
Test Scan / Scan Selected Exposures are mutually exclusive.

The preview TIFF (``~/.cache/densilume/preview.tiff``) is a
DISPOSABLE preview, not an original scan; it is rewritten on every
Preview click. Exposure scans and every pass/merge/adjust/depth
product are NEW files; nothing captured is ever modified in place.
"""

import os
import threading
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")

from gi.repository import Adw, Gtk, GLib, Gio

from .. import acquire, depth
from ..acquire import (
    list_scanners,
    is_scanner_healthy,
    scan_8bit,
    ScannerNotReady,
    AcquisitionError,
)
from ..export import batch_base_name, reserve_batch_index, sanitize_batch_name
from .preview_canvas import PREVIEW_FILE
from .preview_window import PreviewWindow

#: Preview-quality choice ids in ComboRow order (issues #46/#54/#55).
PREVIEW_QUALITY_IDS = ("detailed", "fast", "ultra")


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
        self._preview_running = False  # a preview scan thread is running
        self._scan_running = False  # a Start Scan thread is running
        self._preview_requested_mm = None  # preview_scan geometry, for reference
        self._pulse_source = None
        self._preview_window = None  # created once, reused (issue #55)
        # Batch counter fallback when no Settings is wired (issue #105).
        self._batch_counters = {}

        self._build_ui()
        self._apply_settings()

    def _build_ui(self):
        # --- Header ---
        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        title_icon = Gtk.Image.new_from_icon_name("scanner-symbolic")
        title_icon.add_css_class("page-title-icon")
        title_icon.set_pixel_size(24)
        header.append(title_icon)
        title = Gtk.Label(label="Scan")
        title.add_css_class("page-title")
        title.set_halign(Gtk.Align.START)
        header.append(title)
        self.append(header)

        # --- Scanner status ---
        status_frame = Adw.PreferencesGroup(
            title="Scanner Status",
            description="The Epson V550 must be powered on and ready to scan.",
        )
        self._status_row = Adw.ActionRow(title="Checking…")
        status_frame.add(self._status_row)
        self._refresh_button = Gtk.Button(label="Refresh")
        self._refresh_button.connect("clicked", self._on_refresh)
        self._refresh_button.set_tooltip_text("Check again for a connected scanner")
        self._status_row.add_suffix(self._refresh_button)
        self.append(status_frame)

        # --- Scan settings ---
        settings_frame = Adw.PreferencesGroup(
            title="Scan Settings",
            description=(
                "Capture is always 8-bit (ADR-0006); the output bit "
                "depth is upconverted after the scan."
            ),
        )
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

        # Preview quality (issues #46/#54/#55). Detailed is a true
        # 400-dpi scan; Fast is the backend's preview mode whose TIFF
        # dpi tag lies; Ultra is a true 800-dpi scan to pinpoint
        # frames (the ~60-120 s full-TPU time is in the tooltip).
        self._quality_row = Adw.ComboRow(title="Preview Quality")
        quality_model = Gtk.StringList()
        quality_model.append("Detailed (400 dpi)")
        quality_model.append("Fast (preview mode)")
        quality_model.append("Ultra (800 dpi)")
        self._quality_row.set_model(quality_model)
        self._quality_row.set_selected(0)
        self._quality_row.set_subtitle(
            "Detailed is a true 400-dpi scan (~20–35 s); Fast uses the "
            "scanner's preview mode (~25 s but ~300 dpi and the TIFF "
            "tag lies — quality is lower); Ultra scans at 800 dpi"
        )
        self._quality_row.set_tooltip_text(
            "Preview quality: Detailed scans at 400 dpi; Fast uses the "
            "scanner's lower-resolution preview mode; Ultra (800 dpi) "
            "is sharp enough to pinpoint frames — a full TPU area "
            "takes ~60–120 s"
        )
        _set_accessible_label(self._quality_row, "Preview quality")
        self._quality_row.connect("notify::selected", self._on_quality_changed)
        settings_frame.add(self._quality_row)

        # --- Output ---
        output_frame = Adw.PreferencesGroup(
            title="Output",
            description="Where the scan file is written — originals are never modified.",
        )
        self.append(output_frame)

        self._output_row = Adw.ActionRow(
            title="Save to…",
            subtitle="Click to choose output location",
        )
        self._output_row.set_activatable(True)
        self._output_row.set_tooltip_text("Choose where the scan file is saved")
        self._output_row.connect("activated", self._on_choose_output)
        output_frame.add(self._output_row)

        self._output_path_label = Gtk.Label(label="/tmp/densilume_scan.tiff")
        self._output_path_label.add_css_class("dim-label")
        self._output_path_label.set_wrap(True)
        self._output_row.add_suffix(self._output_path_label)

        # Batch name (issue #105) — optional, sanitised at use time.
        self._batch_row = Adw.EntryRow(title="Batch name (optional)")
        self._batch_row.set_tooltip_text(
            "Optional batch name (e.g. band + date). Outputs land in a "
            "folder named after the batch next to the chosen scan "
            "output, numbered NAME_001.tiff, NAME_002.tiff, … — the "
            "counter continues across scans. Characters outside "
            "letters, digits, '.', '_' and '-' become '-'. Left empty, "
            "today's naming is kept."
        )
        _set_accessible_label(self._batch_row, "Batch name")
        self._batch_row.connect("changed", self._on_batch_changed)
        output_frame.add(self._batch_row)

        # --- Scan + Preview buttons ---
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

        # The preview opens the SEPARATE preview window (issue #55).
        self._preview_button = Gtk.Button(label="Preview")
        self._preview_button.set_tooltip_text(
            "Scan a preview of the whole platen and open the preview "
            "window, where exposures can be drawn, zoomed, tweaked per "
            "exposure and scanned individually (Ctrl+P)"
        )
        _set_accessible_label(self._preview_button, "Preview the scan")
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

    # --- scanner detection ------------------------------------------------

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

    def _restore_scan_buttons(self):
        """Re-enable scan controls per the last known scanner health."""
        self._scan_button.set_sensitive(self._scanner_ready)
        self._preview_button.set_sensitive(self._scanner_ready)

    # --- settings persistence ---------------------------------------------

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

    def _on_quality_changed(self, row, param):
        """Persist the preview-quality preference (issue #46)."""
        index = int(row.get_selected())
        quality = (
            PREVIEW_QUALITY_IDS[index]
            if 0 <= index < len(PREVIEW_QUALITY_IDS)
            else "detailed"
        )
        self._preview_quality = quality
        if not self._loading and self._settings is not None:
            self._settings.set("preview_quality", quality)

    def _sync_depth_id(self):
        """Keep ``self._depth_id`` pointing at the selected depth id."""
        index = int(self._depth_row.get_selected())
        if 0 <= index < len(self._depth_ids):
            self._depth_id = self._depth_ids[index]
        else:
            self._depth_id = "8"

    def _apply_settings(self):
        """Restore resolution/source/depth/quality from settings (issue #3)."""
        self._preview_quality = "detailed"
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
            quality = str(self._settings.get("preview_quality", "detailed"))
            if quality in PREVIEW_QUALITY_IDS:
                self._quality_row.set_selected(PREVIEW_QUALITY_IDS.index(quality))
                self._preview_quality = quality
            else:
                self._quality_row.set_selected(0)
            self._batch_row.set_text(str(self._settings.get("batch_name") or ""))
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
        dialog.set_current_name("densilume_scan.tiff")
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
                if path:
                    self._output_path_label.set_text(path)
                    self._output_path = path
                    if self._settings is not None:
                        self._settings.set("last_output_dir", str(Path(path).parent))
                    _notify(self, f"Scans will be saved as {Path(path).name}")
        dialog.destroy()

    def _on_batch_changed(self, row):
        """Persist the batch-name field (issue #105)."""
        if not self._loading and self._settings is not None:
            self._settings.set("batch_name", row.get_text())

    # --- single scan (Start Scan) -----------------------------------------

    def _on_scan(self, button):
        """Start the 8-bit scan (plus optional depth conversion)."""
        # Single-scanner contract: never scan while the preview
        # window's Test Scan / Scan Selected Exposures holds the
        # scanner (issue #55).
        if self._preview_window is not None and self._preview_window.is_busy():
            self._status_label.set_text(
                "The preview window is scanning — stop it first."
            )
            return
        self._scan_running = True
        self._scan_button.set_sensitive(False)
        self._preview_button.set_sensitive(False)
        self._status_label.set_text("Scanning…")
        self._start_progress()
        _notify(self, "Scan started — follow the progress below")

        # Parse settings
        res_map = {0: 400, 1: 800, 2: 1600, 3: 3200}
        resolution = res_map.get(self._res_row.get_selected(), 400)

        source = "Transparency Unit" if self._source_row.get_selected() == 1 else "Flatbed"
        film_type = None
        if source == "Transparency Unit":
            film_type = "Negative Film" if self._film_row.get_selected() == 0 else "Positive Film"

        chosen = getattr(self, "_output_path", "/tmp/densilume_scan.tiff")
        depth_id = getattr(self, "_depth_id", "8")
        batch = sanitize_batch_name(self._batch_row.get_text())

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
        def do_scan():
            scan_target = capture_path
            final_target = chosen
            try:
                if batch:
                    # Named batch (issue #105): outputs land in a
                    # <batch>/ folder as <batch>_NNN.tiff, one index
                    # per scan, reserved here in the worker at the
                    # moment the output is written.
                    index = self._reserve_batch_index(batch)
                    base = batch_base_name(batch, index)
                    folder = Path(chosen).parent / batch
                    folder.mkdir(parents=True, exist_ok=True)
                    final_target = str(folder / f"{base}.tiff")
                    scan_target = (
                        final_target
                        if depth_id == "8"
                        else str(folder / f"{base}_capture8.tiff")
                    )
                result = scan_8bit(
                    output_path=scan_target,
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
                        scan_target, final_target, depth_id
                    )
                    GLib.idle_add(
                        self._depth_scan_complete, result, conversion
                    )
            except (ScannerNotReady, AcquisitionError, OSError) as e:
                GLib.idle_add(self._scan_error, str(e))

        thread = threading.Thread(target=do_scan, daemon=True)
        thread.start()

    def _reserve_batch_index(self, batch) -> int:
        """One index per scan for a named batch (issue #105).

        Persisted through the settings store so numbering continues
        across scans and app sessions; without settings it falls back
        to the same single counter implementation in memory.
        """
        if self._settings is not None:
            return self._settings.reserve_batch_index(batch)
        return reserve_batch_index(self._batch_counters, batch)

    def _scan_complete(self, result):
        """Handle a successful scan (depth "8" — today's behavior)."""
        self._scan_running = False
        self._stop_progress()
        self._scan_button.set_sensitive(self._scanner_ready)
        self._preview_button.set_sensitive(self._scanner_ready)
        size_mb = result.get("file_size", 0) / (1024 * 1024)
        self._status_label.set_text(
            f"Scan complete: {result['output_path']} "
            f"({size_mb:.1f} MiB in {result['duration']:.1f}s)"
        )
        self._scan_result = result
        _notify(self, "Scan complete")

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
        self._scan_running = False
        self._stop_progress()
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
            _notify(self, "Scan complete")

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
        self._scan_running = False
        self._stop_progress()
        self._scan_button.set_sensitive(self._scanner_ready)
        self._preview_button.set_sensitive(self._scanner_ready)
        self._status_label.set_text(f"Scan failed: {error_msg}")

    # --- preview window (issue #55) --------------------------------------

    def is_busy(self):
        """True while any scan (Start Scan or Preview) is running."""
        return self._preview_running or self._scan_running

    def _scan_config(self):
        """The current scan settings for the preview window (issue #55)."""
        res_map = {0: 400, 1: 800, 2: 1600, 3: 3200}
        resolution = res_map.get(self._res_row.get_selected(), 400)
        source = "Transparency Unit" if self._source_row.get_selected() == 1 else "Flatbed"
        film_type = None
        if source == "Transparency Unit":
            film_type = "Negative Film" if self._film_row.get_selected() == 0 else "Positive Film"
        return {
            "resolution": resolution,
            "source": source,
            "film_type": film_type,
            "depth_id": getattr(self, "_depth_id", "8"),
            "output_path": getattr(
                self, "_output_path", "/tmp/densilume_scan.tiff"
            ),
            "batch_name": self._batch_row.get_text(),
        }

    def _get_preview_window(self):
        """The preview window — created once and reused (issue #55)."""
        if self._preview_window is None:
            window = PreviewWindow(
                settings=self._settings,
                on_scan_completed=self._route_outputs,
            )
            window.set_busy_provider(self.is_busy)
            # The preview window's toasts reuse the MAIN window's
            # overlay (issue #14's) — no second overlay (issue #56).
            window.set_toast_sink(lambda title: _notify(self, title))
            root = self.get_ancestor(Gtk.Window)
            if root is not None:
                window.set_transient_for(root)
            self._preview_window = window
        self._preview_window.set_scan_config(self._scan_config())
        return self._preview_window

    def _on_preview(self, button):
        """Preview: scan the whole platen into the preview window (Ctrl+P)."""
        if self._preview_running or self._scan_running:
            return
        window = self._get_preview_window()
        if window.is_busy():
            self._status_label.set_text(
                "The preview window is scanning — stop it first."
            )
            return
        window.present()

        config = self._scan_config()
        quality = getattr(self, "_preview_quality", "detailed")

        self._preview_running = True
        self._scan_button.set_sensitive(False)
        self._preview_button.set_sensitive(False)
        self._status_label.set_text("Scanning a preview of the whole platen…")
        self._start_progress()
        _notify(self, "Preview scan started")

        def do_preview():
            try:
                preview_file = Path(str(PREVIEW_FILE))
                preview_file.parent.mkdir(parents=True, exist_ok=True)
                result = acquire.preview_scan(
                    str(preview_file),
                    source=config["source"],
                    film_type=config["film_type"],
                    quality=quality,
                )
                GLib.idle_add(self._preview_done, result)
            except Exception as exc:  # ScannerNotReady, AcquisitionError, …
                GLib.idle_add(self._preview_failed, str(exc))

        threading.Thread(target=do_preview, daemon=True).start()

    def _preview_finished(self):
        """Leave the busy preview state; re-enable the scan controls."""
        self._preview_running = False
        self._stop_progress()
        self._restore_scan_buttons()

    def _preview_failed(self, message):
        """Honest failure: the page recovers, nothing is inferred."""
        self._preview_finished()
        self._status_label.set_text(f"Preview scan failed: {message}")
        if self._preview_window is not None:
            self._preview_window.set_status(f"Preview scan failed: {message}")

    def _preview_done(self, result):
        """Idle callback: the preview landed — hand it to the window."""
        width = int(result.get("width") or 0)
        height = int(result.get("height") or 0)
        # The geometry preview_scan actually used — kept for reference.
        self._preview_requested_mm = result.get("requested_mm")

        if width <= 0 or height <= 0:
            self._preview_failed("the preview scan reported no image size")
            return

        self._preview_finished()
        window = self._get_preview_window()
        window.show_preview(result)

    def _route_outputs(self, paths):
        """One output -> on_scan_complete, several -> handle_opened_files."""
        if not paths:
            return
        root = self.get_ancestor(Gtk.Window)
        if root is None:
            return
        if len(paths) == 1:
            if hasattr(root, "on_scan_complete"):
                root.on_scan_complete(paths[0])
        elif hasattr(root, "handle_opened_files"):
            root.handle_opened_files(list(paths))

    # --- progress ----------------------------------------------------------

    def _start_progress(self):
        self._progress_bar.set_visible(True)
        self._progress_bar.pulse()
        if self._pulse_source is None:
            self._pulse_source = GLib.timeout_add(120, self._pulse_tick)

    def _stop_progress(self):
        self._progress_bar.set_visible(False)
        if self._pulse_source is not None:
            GLib.source_remove(self._pulse_source)
            self._pulse_source = None

    def _pulse_tick(self):
        if not self._progress_bar.get_visible():
            self._pulse_source = None
            return GLib.SOURCE_REMOVE
        self._progress_bar.pulse()
        return GLib.SOURCE_CONTINUE

    def _set_status_text(self, text):
        self._status_label.set_text(text)
