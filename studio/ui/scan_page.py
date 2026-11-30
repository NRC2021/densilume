"""Scan pane — 8-bit acquisition from the Epson V550.

Provides scanner detection, resolution/source/film-type controls, and
a scan button that writes a TIFF to a user-chosen location. Capture is
8-bit (a verified limitation, ADR-0006); the Output Bit Depth row
(issue #35) offers honestly-labeled upconverted output files via
``studio/depth.py``.

The preview is EMBEDDED on this page (issue #46, ADR-0008): pressing
``Preview`` runs ``acquire.preview_scan`` and shows the result in the
inline ``studio/ui/preview_canvas.PreviewCanvas`` — no separate
window. Frame detection (``studio/framedetect.py``) seeds editable
"exposures"; the owner draws/moves/resizes/deletes boxes by hand,
zooms into each, sets per-exposure brightness/contrast and optional
multi-pass, and "Scan Selected Exposures…" scans each ticked exposure
to its own file (``{stem}_exposureNN.tiff``) via one
``acquire.scan_frame`` call per pass — a failing exposure never stops
the rest, and Stop/Escape lands between items honestly (the scan in
progress finishes).

Single-scanner contract: Start Scan, Preview and Scan Selected
Exposures are mutually exclusive; all scan controls are insensitive
while any of them runs.

The preview TIFF (``~/.cache/pickle-negatives/preview.tiff``) is a
DISPOSABLE preview, not an original scan. Exposure scans and every
pass/merge/depth product are NEW files; nothing captured is ever
modified in place and multi-pass pass files are kept on disk.
"""

import os
import threading
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")

from gi.repository import Adw, Gdk, GdkPixbuf, Gtk, GLib, Gio

from .. import acquire, depth, framedetect, hdr
from ..acquire import (
    list_scanners,
    is_scanner_healthy,
    scan_8bit,
    ScannerNotReady,
    AcquisitionError,
)
from .preview_canvas import (
    PREVIEW_FILE,
    PreviewCanvas,
    format_exposure_label,
    mm_to_scan_area_v2,
)

#: Preview-quality choice ids in ComboRow order (issue #46).
PREVIEW_QUALITY_IDS = ("detailed", "fast")

#: Default extra-pass brightness offset when settings are unavailable.
DEFAULT_OFFSET = -40


def _set_accessible_label(widget, label):
    """Best-effort screen-reader label for a widget (issue #8).

    update_property is the GTK4 way to announce a control, but
    PyGObject builds vary, so a failure is ignored rather than fatal.
    """
    try:
        widget.update_property([Gtk.AccessibleProperty.LABEL], [label])
    except Exception:
        pass


def _source_bounds(source):
    """Source-aware scan-area bounds for mm clamping (never hardcoded)."""
    if source == "Transparency Unit":
        return (acquire.TPU_MAX_X_MM, acquire.TPU_MAX_Y_MM)
    return (acquire.PLATEN_MAX_X_MM, acquire.PLATEN_MAX_Y_MM)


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
        self._exposure_session_running = False  # an exposure session runs
        self._stop_requested = False
        self._preview_requested_mm = None  # preview_scan geometry, for reference
        self._pulse_source = None

        # Default extra-pass offset for new exposures (issue #46): the
        # per-exposure values live in the exposure dicts at runtime and
        # are NEVER persisted; the multiexposure_* settings remain the
        # defaults new exposures start from.
        self._offset_default = DEFAULT_OFFSET
        if self._settings is not None:
            try:
                self._offset_default = int(
                    self._settings.get("multiexposure_offset", DEFAULT_OFFSET)
                )
            except (TypeError, ValueError):
                self._offset_default = DEFAULT_OFFSET

        self._build_ui()
        self._apply_settings()

        # Escape stops a running exposure session honestly (issue #46);
        # the canvas consumes Escape first while a rubber band is active.
        key_controller = Gtk.EventControllerKey()
        key_controller.connect("key-pressed", self._on_key_pressed)
        self.add_controller(key_controller)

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

        # Preview quality (issue #46). Detailed is a true 400-dpi scan;
        # Fast is the backend's preview mode whose TIFF dpi tag lies.
        self._quality_row = Adw.ComboRow(title="Preview Quality")
        quality_model = Gtk.StringList()
        quality_model.append("Detailed (400 dpi)")
        quality_model.append("Fast (preview mode)")
        self._quality_row.set_model(quality_model)
        self._quality_row.set_selected(0)
        self._quality_row.set_subtitle(
            "Detailed is a true 400-dpi scan (~20–35 s); Fast uses the "
            "scanner's preview mode (~25 s but ~300 dpi and the TIFF "
            "tag lies — quality is lower)"
        )
        self._quality_row.set_tooltip_text(
            "Preview quality: Detailed scans at 400 dpi; Fast uses the "
            "scanner's lower-resolution preview mode"
        )
        _set_accessible_label(self._quality_row, "Preview quality")
        self._quality_row.connect("notify::selected", self._on_quality_changed)
        settings_frame.add(self._quality_row)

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

        # Inline preview (issue #46): the preview appears immediately
        # on THIS page — no separate window.
        self._preview_button = Gtk.Button(label="Preview")
        self._preview_button.set_tooltip_text(
            "Scan a preview of the whole platen and show it below, "
            "where exposures can be drawn, zoomed and scanned "
            "individually (Ctrl+P)"
        )
        _set_accessible_label(self._preview_button, "Preview the scan")
        self._preview_button.connect("clicked", self._on_preview)
        self._preview_button.set_sensitive(False)  # until a healthy scanner
        button_box.append(self._preview_button)

        # --- Inline preview section (revealed after the first preview) ---
        self._build_preview_section()

        # --- Status area ---
        self._status_label = Gtk.Label()
        self._status_label.set_wrap(True)
        self.append(self._status_label)

        self._progress_bar = Gtk.ProgressBar()
        self._progress_bar.set_visible(False)
        self.append(self._progress_bar)

        # Initial device check
        GLib.idle_add(self._check_scanner)

    def _build_preview_section(self):
        """The embedded preview: canvas, zoom controls, exposures."""
        self._preview_revealer = Gtk.Revealer()
        self._preview_revealer.set_transition_type(
            Gtk.RevealerTransitionType.SLIDE_DOWN
        )
        preview_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self._preview_revealer.set_child(preview_box)
        self.append(self._preview_revealer)

        # The canvas handles its own zoom/pan — no ScrolledWindow.
        self._canvas = PreviewCanvas()
        self._canvas.set_vexpand(True)
        self._canvas.set_tooltip_text(
            "Drag on empty space to draw an exposure box; drag inside a "
            "box to move it; drag its corner handles to resize; "
            "double-click to zoom to it; scroll to zoom; Ctrl+drag or "
            "middle-drag to pan; Delete removes the selected exposure"
        )
        _set_accessible_label(self._canvas, "Preview image with exposure boxes")
        self._canvas.on_exposures_changed = self._on_canvas_exposures_changed
        self._canvas.on_selection_changed = self._on_canvas_selection_changed
        self._canvas.default_multipass = self._default_multipass()
        preview_box.append(self._canvas)

        # Zoom + detection controls.
        controls = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        controls.set_halign(Gtk.Align.CENTER)
        preview_box.append(controls)

        self._detect_button = Gtk.Button(label="Detect Frames")
        self._detect_button.set_tooltip_text(
            "Re-run frame detection on the current preview (no new scan)"
        )
        _set_accessible_label(self._detect_button, "Detect frames")
        self._detect_button.connect("clicked", self._on_detect_frames)
        controls.append(self._detect_button)

        self._zoom_in_button = Gtk.Button.new_from_icon_name("zoom-in-symbolic")
        self._zoom_in_button.set_tooltip_text("Zoom in")
        _set_accessible_label(self._zoom_in_button, "Zoom in")
        self._zoom_in_button.connect("clicked", lambda b: self._canvas.zoom_in())
        controls.append(self._zoom_in_button)

        self._zoom_out_button = Gtk.Button.new_from_icon_name("zoom-out-symbolic")
        self._zoom_out_button.set_tooltip_text("Zoom out")
        _set_accessible_label(self._zoom_out_button, "Zoom out")
        self._zoom_out_button.connect("clicked", lambda b: self._canvas.zoom_out())
        controls.append(self._zoom_out_button)

        self._zoom_fit_button = Gtk.Button(label="Fit")
        self._zoom_fit_button.set_tooltip_text("Fit the whole preview in view")
        _set_accessible_label(self._zoom_fit_button, "Fit preview in view")
        self._zoom_fit_button.connect("clicked", lambda b: self._canvas.zoom_fit())
        controls.append(self._zoom_fit_button)

        self._zoom_100_button = Gtk.Button(label="100%")
        self._zoom_100_button.set_tooltip_text("Show pixels at 1:1")
        _set_accessible_label(self._zoom_100_button, "Zoom to 100 percent")
        self._zoom_100_button.connect("clicked", lambda b: self._canvas.zoom_100())
        controls.append(self._zoom_100_button)

        # Exposure checklist.
        self._exposures_group = Adw.PreferencesGroup(
            title="Exposures",
            description=(
                "Tick the exposures to scan — each scans to its own "
                "file. Click a row to select it for per-exposure "
                "settings."
            ),
        )
        preview_box.append(self._exposures_group)
        self._exposure_rows = []  # [{"row", "check", "remove"}]
        self._all_row = None
        self._none_row = None
        self._rebuild_exposure_checklist()

        # Per-exposure settings (shown for the selected exposure).
        self._exposure_settings_group = Adw.PreferencesGroup(title="Exposure")
        self._exposure_settings_group.set_visible(False)
        preview_box.append(self._exposure_settings_group)

        self._brightness_row = Adw.SpinRow(title="Brightness")
        self._brightness_row.set_adjustment(
            Gtk.Adjustment(
                value=0, lower=-100, upper=100,
                step_increment=1, page_increment=10, page_size=0,
            )
        )
        self._brightness_row.set_subtitle(
            "Brightness shift (-100..100) for this exposure only"
        )
        self._brightness_row.set_tooltip_text(
            "Brightness shift for this exposure, -100 to 100"
        )
        _set_accessible_label(self._brightness_row, "Exposure brightness")
        self._brightness_row.connect("notify::value", self._on_brightness_changed)
        self._exposure_settings_group.add(self._brightness_row)

        self._contrast_row = Adw.SpinRow(title="Contrast")
        self._contrast_row.set_adjustment(
            Gtk.Adjustment(
                value=0, lower=-100, upper=100,
                step_increment=1, page_increment=10, page_size=0,
            )
        )
        self._contrast_row.set_subtitle(
            "Contrast shift (-100..100) for this exposure only"
        )
        self._contrast_row.set_tooltip_text(
            "Contrast shift for this exposure, -100 to 100"
        )
        _set_accessible_label(self._contrast_row, "Exposure contrast")
        self._contrast_row.connect("notify::value", self._on_contrast_changed)
        self._exposure_settings_group.add(self._contrast_row)

        self._multi_switch = Adw.SwitchRow(
            title="Multi-pass capture (auto-align and merge)",
        )
        self._multi_switch.set_subtitle(
            "Scans a second pass at a shifted brightness, automatically "
            "aligns it with the first, and merges the two into ONE file — "
            "no more misaligned multi-exposure layers. Capture stays 8-bit; "
            "the align and merge are done in software."
        )
        self._multi_switch.set_tooltip_text(
            "Multi-pass capture for this exposure: brightness-shifted "
            "passes, auto-aligned and merged in software"
        )
        _set_accessible_label(
            self._multi_switch, "Multi-pass capture, auto-align and merge"
        )
        self._multi_switch.connect("notify::active", self._on_multi_toggled)
        self._exposure_settings_group.add(self._multi_switch)

        self._offset_row = Adw.SpinRow(title="Extra-pass brightness offset")
        self._offset_row.set_adjustment(
            Gtk.Adjustment(
                value=self._offset_default, lower=-100, upper=100,
                step_increment=5, page_increment=25, page_size=0,
            )
        )
        self._offset_row.set_subtitle(
            "Brightness shift (-100..100) applied to the second pass "
            "before alignment and merging"
        )
        self._offset_row.set_tooltip_text(
            "Extra-pass brightness offset, -100 to 100"
        )
        _set_accessible_label(
            self._offset_row, "Extra-pass brightness offset"
        )
        self._offset_row.connect("notify::value", self._on_offset_changed)
        self._exposure_settings_group.add(self._offset_row)

        self._exp_remove_row = Adw.ActionRow(title="Remove this exposure")
        self._exp_remove_row.set_tooltip_text(
            "Remove this exposure from the list"
        )
        self._exp_remove_button = Gtk.Button(label="Remove")
        self._exp_remove_button.set_valign(Gtk.Align.CENTER)
        self._exp_remove_button.set_tooltip_text("Remove this exposure")
        _set_accessible_label(self._exp_remove_button, "Remove this exposure")
        self._exp_remove_button.connect("clicked", self._on_exp_remove_clicked)
        self._exp_remove_row.add_suffix(self._exp_remove_button)
        self._exposure_settings_group.add(self._exp_remove_row)

        # Scan Selected Exposures… + honest Stop.
        actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        actions.set_halign(Gtk.Align.CENTER)
        preview_box.append(actions)

        self._scan_exposures_button = Gtk.Button(label="Scan Selected Exposures…")
        self._scan_exposures_button.add_css_class("suggested-action")
        self._scan_exposures_button.add_css_class("pill")
        self._scan_exposures_button.set_tooltip_text(
            "Scan every ticked exposure to its own file "
            f"({depth.DEPTH_NOTE})"
        )
        _set_accessible_label(self._scan_exposures_button, "Scan selected exposures")
        self._scan_exposures_button.connect("clicked", self._on_scan_exposures)
        actions.append(self._scan_exposures_button)

        self._stop_button = Gtk.Button(label="Stop")
        self._stop_button.set_sensitive(False)
        self._stop_button.set_tooltip_text(
            "Stop after the scan in progress (it finishes honestly)"
        )
        _set_accessible_label(self._stop_button, "Stop the exposure scans")
        self._stop_button.connect("clicked", self._on_stop_clicked)
        actions.append(self._stop_button)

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

    # --- single scan (Start Scan) -----------------------------------------

    def _on_scan(self, button):
        """Start the 8-bit scan (plus optional depth conversion)."""
        self._scan_button.set_sensitive(False)
        self._preview_button.set_sensitive(False)
        self._status_label.set_text("Scanning…")
        self._start_progress()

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
        self._stop_progress()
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
        self._stop_progress()
        self._scan_button.set_sensitive(self._scanner_ready)
        self._preview_button.set_sensitive(self._scanner_ready)
        self._status_label.set_text(f"Scan failed: {error_msg}")

    # --- inline preview (issue #46) ---------------------------------------

    def _on_preview(self, button):
        """Preview: scan the whole platen and show it inline (Ctrl+P)."""
        if self._preview_running or self._exposure_session_running:
            return

        source = "Transparency Unit" if self._source_row.get_selected() == 1 else "Flatbed"
        film_type = None
        if source == "Transparency Unit":
            film_type = "Negative Film" if self._film_row.get_selected() == 0 else "Positive Film"
        quality = getattr(self, "_preview_quality", "detailed")

        self._preview_running = True
        self._scan_button.set_sensitive(False)
        self._preview_button.set_sensitive(False)
        self._status_label.set_text("Scanning a preview of the whole platen…")
        self._start_progress()

        def do_preview():
            try:
                preview_file = Path(str(PREVIEW_FILE))
                preview_file.parent.mkdir(parents=True, exist_ok=True)
                result = acquire.preview_scan(
                    str(preview_file),
                    source=source,
                    film_type=film_type,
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

    def _preview_done(self, result):
        """Idle callback: the preview scan returned; show and detect."""
        width = int(result.get("width") or 0)
        height = int(result.get("height") or 0)
        dpi = result.get("dpi") or (400.0, 400.0)
        # The geometry preview_scan actually used — kept for reference.
        self._preview_requested_mm = result.get("requested_mm")

        if width <= 0 or height <= 0:
            self._preview_failed("the preview scan reported no image size")
            return

        output_path = str(result.get("output_path") or PREVIEW_FILE)
        try:
            # Full-resolution texture: the canvas zooms up to 8x and
            # the owner asked for a CLEARER preview (issue #46).
            pixbuf = GdkPixbuf.Pixbuf.new_from_file(output_path)
            texture = Gdk.Texture.new_for_pixbuf(pixbuf)
        except Exception as exc:
            self._preview_failed(f"the preview image could not be loaded: {exc}")
            return

        self._preview_finished()
        self._canvas.set_preview(
            texture, (width, height), (float(dpi[0]), float(dpi[1]))
        )
        self._preview_revealer.set_reveal_child(True)
        self._run_detection()

    def _on_detect_frames(self, button):
        """Re-run detection on the current preview (no new scan)."""
        if self._canvas.get_preview_px_size() is None:
            self._status_label.set_text("Press Preview first — no preview scan yet.")
            return
        self._run_detection()

    def _run_detection(self):
        """Auto-detection is a helper: results become editable exposures."""
        detection = framedetect.detect_frames(str(PREVIEW_FILE))
        frames = detection.get("frames") or []
        if frames:
            exposures = [
                self._canvas.make_exposure(
                    (box["x0"], box["y0"], box["x1"], box["y1"]),
                    self._default_multipass(),
                )
                for box in frames
            ]
            self._canvas.set_exposures(exposures)
            self._status_label.set_text(
                f"{len(frames)} exposures detected — untick or redraw "
                f"boxes to adjust"
            )
        else:
            note = (
                detection.get("note")
                or detection.get("error")
                or "no inter-frame gaps found"
            )
            self._canvas.set_exposures([])
            self._status_label.set_text(
                f"No exposures detected ({note}) — adjust the strip "
                f"placement so gaps between frames are visible — or draw "
                f"boxes by hand"
            )

    def _default_multipass(self):
        """Multi-pass default for a NEW exposure (settings defaults)."""
        if self._settings is None:
            return None
        if not self._settings.get("multiexposure_enabled", False):
            return None
        try:
            return int(self._settings.get("multiexposure_offset", DEFAULT_OFFSET))
        except (TypeError, ValueError):
            return DEFAULT_OFFSET

    # --- exposure checklist + per-exposure settings ------------------------

    def _on_canvas_exposures_changed(self):
        """Canvas state -> checklist rows + per-exposure settings."""
        exposures = self._canvas.exposures
        if len(self._exposure_rows) != len(exposures):
            self._rebuild_exposure_checklist()
        else:
            # Geometry edits (draw/move/resize) only change labels.
            self._loading = True
            try:
                for index, exposure in enumerate(exposures):
                    entry = self._exposure_rows[index]
                    entry["row"].set_title(
                        format_exposure_label(index + 1, exposure["mm"])
                    )
                    entry["check"].set_active(bool(exposure.get("checked")))
            finally:
                self._loading = False
        self._update_exposure_settings()

    def _on_canvas_selection_changed(self):
        """Canvas selection -> row highlight + per-exposure settings."""
        self._sync_selection_rows()
        self._update_exposure_settings()

    def _rebuild_exposure_checklist(self):
        """Rebuild the All/None rows and one row per exposure."""
        for entry in self._exposure_rows:
            self._exposures_group.remove(entry["row"])
        if self._all_row is not None:
            self._exposures_group.remove(self._all_row)
            self._exposures_group.remove(self._none_row)
        self._exposure_rows = []

        self._all_row = Adw.ActionRow(
            title="All", subtitle="Tick every exposure for scanning"
        )
        self._all_row.set_activatable(True)
        self._all_row.set_tooltip_text("Tick every exposure for scanning")
        self._all_row.connect("activated", self._on_all_activated)
        self._exposures_group.add(self._all_row)

        self._none_row = Adw.ActionRow(
            title="None", subtitle="Untick every exposure"
        )
        self._none_row.set_activatable(True)
        self._none_row.set_tooltip_text("Untick every exposure")
        self._none_row.connect("activated", self._on_none_activated)
        self._exposures_group.add(self._none_row)

        for index, exposure in enumerate(self._canvas.exposures):
            row = Adw.ActionRow(
                title=format_exposure_label(index + 1, exposure["mm"])
            )
            row.set_activatable(True)
            row.set_tooltip_text("Select this exposure for per-exposure settings")
            row.connect("activated", self._make_row_handler(index))

            check = Gtk.CheckButton()
            check.set_valign(Gtk.Align.CENTER)
            check.set_active(bool(exposure.get("checked")))
            check.set_tooltip_text("Include this exposure in the scan")
            _set_accessible_label(check, f"Scan exposure {index + 1}")
            check.connect("toggled", self._make_check_handler(index))
            row.add_suffix(check)

            remove = Gtk.Button.new_from_icon_name("edit-delete-symbolic")
            remove.set_valign(Gtk.Align.CENTER)
            remove.set_tooltip_text(f"Remove exposure {index + 1}")
            _set_accessible_label(remove, f"Remove exposure {index + 1}")
            remove.connect("clicked", self._make_remove_handler(index))
            row.add_suffix(remove)

            self._exposures_group.add(row)
            self._exposure_rows.append({"row": row, "check": check, "remove": remove})

        self._sync_selection_rows()

    def _make_check_handler(self, index):
        def handler(check):
            if self._loading:
                return
            if 0 <= index < len(self._canvas.exposures):
                self._canvas.exposures[index]["checked"] = bool(check.get_active())

        return handler

    def _make_row_handler(self, index):
        def handler(row):
            self._canvas.set_selected(index)

        return handler

    def _make_remove_handler(self, index):
        def handler(button):
            self._canvas.remove_exposure(index)

        return handler

    def _sync_selection_rows(self):
        """Highlight the checklist row of the selected exposure."""
        selected = self._canvas.get_selected_index()
        for index, entry in enumerate(self._exposure_rows):
            if index == selected:
                entry["row"].add_css_class("selected")
            else:
                entry["row"].remove_css_class("selected")

    def _on_all_activated(self, row):
        self._set_all_checked(True)

    def _on_none_activated(self, row):
        self._set_all_checked(False)

    def _set_all_checked(self, checked):
        self._loading = True
        try:
            for exposure in self._canvas.exposures:
                exposure["checked"] = bool(checked)
            for entry in self._exposure_rows:
                entry["check"].set_active(bool(checked))
        finally:
            self._loading = False

    def _selected_exposure(self):
        return self._canvas.selected_exposure()

    def _update_exposure_settings(self):
        """Show/refresh the per-exposure settings for the selection.

        Values live in the exposure dict (runtime state — per-exposure
        values are NEVER persisted); spin changes update the dict
        immediately.
        """
        exposure = self._selected_exposure()
        if exposure is None:
            self._exposure_settings_group.set_visible(False)
            return
        index = self._canvas.get_selected_index()
        self._loading = True
        try:
            self._exposure_settings_group.set_title(f"Exposure {index + 1}")
            self._brightness_row.set_value(int(exposure.get("brightness") or 0))
            self._contrast_row.set_value(int(exposure.get("contrast") or 0))
            multipass = exposure.get("multipass")
            self._multi_switch.set_active(multipass is not None)
            self._offset_row.set_value(
                int(multipass) if multipass is not None else self._offset_default
            )
        finally:
            self._loading = False
        self._offset_row.set_sensitive(exposure.get("multipass") is not None)
        self._exposure_settings_group.set_visible(True)

    def _on_brightness_changed(self, row, param):
        if self._loading:
            return
        exposure = self._selected_exposure()
        if exposure is None:
            return
        exposure["brightness"] = int(row.get_value())

    def _on_contrast_changed(self, row, param):
        if self._loading:
            return
        exposure = self._selected_exposure()
        if exposure is None:
            return
        exposure["contrast"] = int(row.get_value())

    def _on_multi_toggled(self, row, param):
        if self._loading:
            return
        exposure = self._selected_exposure()
        if exposure is None:
            return
        if row.get_active():
            exposure["multipass"] = int(self._offset_row.get_value())
        else:
            exposure["multipass"] = None
        self._offset_row.set_sensitive(row.get_active())

    def _on_offset_changed(self, row, param):
        if self._loading:
            return
        value = int(row.get_value())
        self._offset_default = value
        exposure = self._selected_exposure()
        if exposure is not None and exposure.get("multipass") is not None:
            exposure["multipass"] = value

    def _on_exp_remove_clicked(self, button):
        self._canvas.remove_selected()

    # --- Scan Selected Exposures (issue #46) -------------------------------

    def _on_scan_exposures(self, button):
        """Scan every ticked exposure to its own file."""
        if self._exposure_session_running or self._preview_running:
            return
        selected = [
            (index, exposure)
            for index, exposure in enumerate(self._canvas.exposures)
            if exposure.get("checked")
        ]
        if not selected:
            self._status_label.set_text(
                "No exposures selected — tick at least one exposure (or "
                "draw boxes by hand) before scanning."
            )
            return

        output = Path(getattr(self, "_output_path", "/tmp/pickle_negatives_scan.tiff"))
        out_dir = str(output.parent)
        stem = output.stem
        depth_id = getattr(self, "_depth_id", "8")

        res_map = {0: 400, 1: 800, 2: 1600, 3: 3200}
        resolution = res_map.get(self._res_row.get_selected(), 400)
        source = "Transparency Unit" if self._source_row.get_selected() == 1 else "Flatbed"
        film_type = None
        if source == "Transparency Unit":
            film_type = "Negative Film" if self._film_row.get_selected() == 0 else "Positive Film"

        self._exposure_session_running = True
        self._stop_requested = False
        self._scan_button.set_sensitive(False)
        self._preview_button.set_sensitive(False)
        self._scan_exposures_button.set_sensitive(False)
        self._stop_button.set_sensitive(True)
        self._start_progress()

        threading.Thread(
            target=self._exposure_worker,
            args=(
                selected, out_dir, stem, depth_id,
                resolution, source, film_type, _source_bounds(source),
            ),
            daemon=True,
        ).start()

    def _exposure_worker(
        self, selected, out_dir, stem, depth_id, resolution, source, film_type, bounds
    ):
        """Background thread: one ``acquire.scan_frame`` call per pass.

        Per the plan correction for issue #46 the loop drives
        ``acquire.scan_frame`` per exposure per pass (NOT
        ``acquire.scan_frames``) so every exposure carries its own
        brightness/contrast; naming, ``_pN`` pass suffixes, the stop
        check and progress are managed here at the UI layer. The stop
        flag is checked before every pass/exposure: the scan in
        progress finishes, the stop lands between items. One
        exposure's failure is recorded and the rest continue.
        """
        outputs = []
        errors = []
        settings_used = []
        stopped = False
        multipass_used = False
        total = len(selected)

        try:
            for nn, (_index, exposure) in enumerate(selected, start=1):
                if self._stop_requested:
                    stopped = True
                    break
                mm = mm_to_scan_area_v2(exposure.get("mm"), bounds)
                brightness = int(exposure.get("brightness") or 0)
                contrast = int(exposure.get("contrast") or 0)
                multipass = exposure.get("multipass")

                final_path = os.path.join(
                    out_dir, f"{stem}_exposure{nn:02d}.tiff"
                )
                if depth_id != "8":
                    # Same convention as the single-scan flow: the
                    # 8-bit product keeps a _capture8 name and the
                    # deep file takes the exposure's final name.
                    target_path = os.path.join(
                        out_dir, f"{stem}_exposure{nn:02d}_capture8.tiff"
                    )
                else:
                    target_path = final_path

                try:
                    if multipass is not None:
                        pass_paths = (
                            os.path.join(out_dir, f"{stem}_exposure{nn:02d}_p1.tiff"),
                            os.path.join(out_dir, f"{stem}_exposure{nn:02d}_p2.tiff"),
                        )
                        pass_settings = (
                            (brightness, contrast),
                            (brightness + int(multipass), contrast),
                        )
                    else:
                        pass_paths = (target_path,)
                        pass_settings = ((brightness, contrast),)

                    scanned = []
                    for pass_path, (pass_b, pass_c) in zip(pass_paths, pass_settings):
                        if self._stop_requested:
                            stopped = True
                            break
                        GLib.idle_add(
                            self._set_status_text,
                            f"Scanning exposure {nn} of {total}…",
                        )
                        acquire.scan_frame(
                            pass_path,
                            mm,
                            pass_b,
                            contrast=pass_c,
                            resolution=resolution,
                            source=source,
                            film_type=film_type,
                        )
                        scanned.append(pass_path)
                    if stopped:
                        break

                    if multipass is not None:
                        merge = hdr.merge_passes(scanned, target_path)
                        if not merge.get("success"):
                            errors.append(
                                (nn, f"merge failed: {merge.get('error')}")
                            )
                            continue
                        multipass_used = True

                    if depth_id != "8":
                        conversion = depth.convert_depth(
                            target_path, final_path, depth_id
                        )
                        if not conversion.get("success"):
                            errors.append(
                                (
                                    nn,
                                    f"depth conversion failed: "
                                    f"{conversion.get('error')} — the 8-bit "
                                    f"capture is preserved at {target_path}",
                                )
                            )
                            continue

                    outputs.append(final_path)
                    summary = (
                        f"exposure {nn}: brightness {brightness:+d}, "
                        f"contrast {contrast:+d}"
                    )
                    if multipass is not None:
                        summary += f", multi-pass offset {int(multipass):+d}"
                    settings_used.append(summary)
                except Exception as exc:  # one failure never stops the rest
                    errors.append((nn, str(exc)))
        except Exception as exc:  # session-level safety net
            GLib.idle_add(
                self._exposure_session_done,
                outputs,
                errors,
                {
                    "stopped": stopped,
                    "total": total,
                    "depth_id": depth_id,
                    "multipass_used": multipass_used,
                    "settings_used": settings_used,
                    "session_error": str(exc),
                },
            )
            return

        GLib.idle_add(
            self._exposure_session_done,
            outputs,
            errors,
            {
                "stopped": stopped,
                "total": total,
                "depth_id": depth_id,
                "multipass_used": multipass_used,
                "settings_used": settings_used,
                "session_error": None,
            },
        )

    def _exposure_session_done(self, outputs, errors, info):
        """Idle callback: the session ended — honest summary + routing."""
        self._exposure_session_running = False
        self._stop_progress()
        self._stop_button.set_sensitive(False)
        self._scan_exposures_button.set_sensitive(True)
        self._restore_scan_buttons()

        depth_id = info.get("depth_id") or "8"
        stopped = bool(info.get("stopped"))
        total = int(info.get("total") or 0)

        parts = []
        if outputs:
            if len(outputs) == 1:
                parts.append(f"1 exposure scanned to {outputs[0]}")
            else:
                directory = os.path.dirname(str(outputs[0])) or "."
                parts.append(f"{len(outputs)} exposures scanned to {directory}")
            settings_used = info.get("settings_used") or []
            if settings_used:
                parts.append("settings used — " + "; ".join(settings_used))
            if info.get("multipass_used"):
                parts.append(
                    "multi-pass exposures were brightness-shifted, "
                    "auto-aligned and merged in software (pass files kept)"
                )
            if depth_id != "8":
                parts.append(
                    f"output depth: {depth.DEPTH_LABELS.get(depth_id, depth_id)}; "
                    "the 8-bit captures are preserved as *_capture8.tiff"
                )
        else:
            parts.append("No exposures were scanned")
        if stopped:
            parts.append(
                "stopped early — the scan in progress was allowed to finish"
            )
        if errors:
            first_nn, first_message = errors[0]
            parts.append(
                f"{len(errors)} of {total} exposure(s) failed — "
                f"exposure {first_nn}: {first_message}"
            )
        if info.get("session_error"):
            parts.append(f"session error: {info['session_error']}")

        self._status_label.set_text("; ".join(parts))

        # Routing: exactly one output feeds the Convert page like a
        # completed scan; several go to the Queue page (a batch of
        # exposures is a queue, not a single conversion).
        self._route_outputs(outputs)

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

    def request_stop(self):
        """Ask the running exposure session to stop (Stop / Escape).

        Honest like the Convert page's Escape: the flag is consulted
        between passes/exposures, so the scan in progress finishes.
        """
        self._stop_requested = True
        if self._exposure_session_running:
            self._status_label.set_text(
                "Stopping — the scan in progress will finish, then the "
                "session ends."
            )

    def _on_stop_clicked(self, button):
        self.request_stop()

    def _on_key_pressed(self, controller, keyval, keycode, state):
        """Escape requests a stop while an exposure session runs."""
        if keyval == Gdk.KEY_Escape and self._exposure_session_running:
            self.request_stop()
            return True
        return False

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
