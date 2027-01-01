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
Test Scan / Scan Selected Exposures are mutually exclusive, and Start
Scan and Preview hold ``jobs.SCANNER_LOCK`` for their whole scan, so a
Queue Scan Jobs run and a scan here never overlap either (issue #183).

Scanner detection never runs on the UI thread (issue #176): the window
runs ``create_scanner_probe()`` and ``create_output_depth_probe()`` on
worker threads at startup and hands the answers to
``apply_scanner_result`` and ``apply_output_depths``; ``Refresh`` runs
the same scanner probe on its own worker thread.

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

from gi.repository import Adw, Gtk, GLib

from .. import acquire, depth, jobs, startup
from ..acquire import list_scanners, scan_8bit
from ..export import batch_base_name, reserve_batch_index, sanitize_batch_name
from . import kit
from .a11y import set_accessible_label
from .preview_canvas import PREVIEW_FILE
from .preview_window import PreviewWindow

#: Preview-quality choice ids in ComboRow order (issues #46/#54/#55).
PREVIEW_QUALITY_IDS = ("detailed", "fast", "ultra")

#: Toast when Refresh is clicked while something is scanning (issue #176).
#: The user manual quotes it verbatim (Scanner status).
REFRESH_BUSY_TEXT = "The scanner is busy — click Refresh when the scan has finished"

#: The scanner status light's subject: its accessible name is
#: "Scanner status: <the row's words>" (issue #255).
SCANNER_STATUS_SUBJECT = "Scanner status"

#: The Scan Settings group's description: why capture is 8-bit, in words
#: for a photographer (issue #255; the verified limit is ADR-0006's).
SCAN_SETTINGS_DESCRIPTION = (
    "Capture is always 8-bit, the most this scanner can deliver; the "
    "output bit depth is upconverted after the scan."
)

#: The next step each error banner gives (issue #255).
SCAN_FAILED_NEXT_STEP = (
    "If the scanner stopped answering, power-cycle it, wait for a solid "
    "green light and click Refresh; otherwise check the Save to… folder "
    "and scan again."
)
DEPTH_FAILED_NEXT_STEP = (
    "The 8-bit capture is untouched at {capture}; use it, or choose another "
    "Output Bit Depth and scan again."
)

#: The actions whose errors the banner keeps apart; also the keys of
#: their runs on the main window's status bar (#257).
SCAN_ACTION = "scan"
PREVIEW_ACTION = "preview"
#: What the page (and the status bar's jobs line) says while a scan runs.
SCANNING_TEXT = "Scanning…"
#: What the page (and the status bar's jobs line) says while a preview runs.
PREVIEW_SCANNING_TEXT = "Scanning a preview of the whole platen…"


def create_scanner_probe():
    """A blocking scanner probe for a worker thread (issue #176).

    The probe runs ``scanimage -L`` once (through this module's
    ``list_scanners``) and works out readiness from that one list. The
    lister is looked up NOW, on the calling thread, so a worker that
    starts late still uses the function that was current when the
    probe was made (tests stub it). The probe never touches GTK.
    """
    lister = list_scanners

    def probe_scanner():
        return startup.create_scanner_check_result(lister())

    return probe_scanner


def create_output_depth_probe():
    """A blocking probe for the selectable output depths (issue #176).

    Wraps ``depth.available_depths()``, whose venv probe can take up
    to 30 s, for a worker thread. Bound now, like
    ``create_scanner_probe``.
    """
    available_depths = depth.available_depths

    def probe_output_depths():
        return tuple(available_depths())

    return probe_output_depths




class ScanPage(Gtk.Box):
    """Scan pane with device detection and 8-bit scan controls."""

    def __init__(self, settings=None, **kwargs):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=16, **kwargs)

        self._settings = settings
        self._loading = False  # suppress save-on-restore
        self._scan_result = None
        self._scanner_ready = False  # last known scanner health
        self._scanner_check_running = False  # a Refresh probe is running
        self._preview_running = False  # a preview scan thread is running
        self._scan_running = False  # a Start Scan thread is running
        #: True from a save-dialog choice until the next Start Scan uses
        #: it: the dialog already asked before replacing that file, so
        #: that one scan may write it. Every other scan to an existing
        #: file takes the next free name (issue #286).
        self._output_confirmed = False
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

        # --- Errors (issue #255): top of the pane, under the header ---
        self._banner = kit.ErrorBanner(pane="Scan")
        kit.add_pane_heading(self, header, self._banner)

        # --- Everything below the heading scrolls (issue #407) ---
        body = kit.create_pane_body()
        self.append(body)

        # --- Scanner status: a light with its words (issue #255) ---
        status_frame = Adw.PreferencesGroup(
            title="Scanner Status",
            description="The Epson V550 must be powered on and ready to scan.",
        )
        self._status_row = kit.StatusLightRow(
            SCANNER_STATUS_SUBJECT, kit.LIGHT_IDLE, "Checking…"
        )
        status_frame.add(self._status_row)
        self._refresh_button = Gtk.Button(label="Refresh")
        self._refresh_button.connect("clicked", self._on_refresh)
        self._refresh_button.set_tooltip_text("Check again for a connected scanner")
        self._status_row.add_suffix(self._refresh_button)
        body.append(status_frame)

        # --- Scan settings ---
        settings_frame = Adw.PreferencesGroup(
            title="Scan Settings",
            description=SCAN_SETTINGS_DESCRIPTION,
        )
        body.append(settings_frame)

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
        # Until the venv probe answers (issue #176: it runs off the UI
        # thread), only the depths that need no venv are offered;
        # apply_output_depths() adds 48/64-bit when it can.
        self._depth_row = Adw.ComboRow(title="Output Bit Depth")
        self._depth_ids = list(depth.ALWAYS_AVAILABLE_DEPTHS)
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
        set_accessible_label(self._quality_row, "Preview Quality")
        self._quality_row.connect("notify::selected", self._on_quality_changed)
        settings_frame.add(self._quality_row)

        # --- Output ---
        output_frame = Adw.PreferencesGroup(
            title="Output",
            description="Where the scan file is written — originals are never modified.",
        )
        body.append(output_frame)

        self._output_row = Adw.ActionRow(
            title="Save to…",
            subtitle="Click to choose output location",
        )
        self._output_row.set_activatable(True)
        self._output_row.set_tooltip_text("Choose where the scan file is saved")
        self._output_row.connect("activated", self._on_choose_output)
        output_frame.add(self._output_row)

        self._output_path_label = Gtk.Label(label="/tmp/lumenosity_scan.tiff")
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
        set_accessible_label(self._batch_row, "Batch name (optional)")
        self._batch_row.connect("changed", self._on_batch_changed)
        output_frame.add(self._batch_row)

        # --- Scan + Preview buttons ---
        button_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        button_box.set_halign(Gtk.Align.CENTER)
        body.append(button_box)

        self._scan_button = Gtk.Button(label="Start Scan")
        self._scan_button.add_css_class("suggested-action")
        self._scan_button.add_css_class("pill")
        self._scan_button.set_size_request(200, 48)
        self._scan_button.set_tooltip_text("Start an 8-bit scan (Ctrl+S)")
        set_accessible_label(self._scan_button, "Start Scan")
        self._scan_button.connect("clicked", self._on_scan)
        button_box.append(self._scan_button)

        # The preview opens the SEPARATE preview window (issue #55).
        self._preview_button = Gtk.Button(label="Preview")
        self._preview_button.set_tooltip_text(
            "Scan a preview of the whole platen and open the preview "
            "window, where exposures can be drawn, zoomed, tweaked per "
            "exposure and scanned individually (Ctrl+P)"
        )
        set_accessible_label(self._preview_button, "Preview the scan")
        self._preview_button.connect("clicked", self._on_preview)
        self._preview_button.set_sensitive(False)  # until a healthy scanner
        button_box.append(self._preview_button)

        # --- Status area ---
        self._status_label = Gtk.Label()
        self._status_label.set_wrap(True)
        body.append(self._status_label)

        self._progress_bar = Gtk.ProgressBar()
        self._progress_bar.set_visible(False)
        body.append(self._progress_bar)

        # No device check here (issue #176): ``scanimage -L`` can take
        # up to 30 s, so the window runs it on a worker thread during
        # startup and hands the result to apply_scanner_result(). The
        # status row reads "Checking…" until then.

    # --- scanner detection ------------------------------------------------

    def _show_scanner_status(self, state, words, detail=""):
        """Show the scanner's light here and on the main window's status bar.

        The status bar uses this page's own words, with the detail in its
        tooltip (issue #257, River R8).
        """
        self._status_row.set_status(state, words, detail)
        kit.report_scanner(self, state, words, detail)

    def apply_scanner_result(self, result):
        """Show a scanner probe's result (``startup.ScannerCheckResult``).

        UI thread only. Sets the status row and gates Start Scan and
        Preview on the scanner being ready. It never turns them back on
        under a running scan or check (:meth:`is_busy`): the scan's own
        completion restores them from the recorded readiness.
        """
        state = result.get_state()
        self._scanner_ready = state == startup.SCANNER_READY

        if state == startup.SCANNER_READY:
            self._show_scanner_status(
                kit.LIGHT_OK,
                "Epson Perfection V550 — Ready",
                f"Device: {result.ready_scanner.device_name}",
            )
            self._scan_button.set_sensitive(not self.is_busy())
            self._preview_button.set_sensitive(not self.is_busy())
            self._status_label.set_text("")
        elif state == startup.SCANNER_NOT_READY:
            self._show_scanner_status(
                kit.LIGHT_WARNING,
                "Scanner detected but not ready",
                "Power-cycle the scanner and wait for a solid green light, "
                "then click Refresh.",
            )
            self._scan_button.set_sensitive(False)
            self._preview_button.set_sensitive(False)
        else:
            self._show_scanner_status(
                kit.LIGHT_ERROR,
                "No scanner detected",
                "Connect the V550, power it on, and click Refresh.",
            )
            self._scan_button.set_sensitive(False)
            self._preview_button.set_sensitive(False)

    def apply_scanner_check_failure(self, message):
        """Show that the scanner probe raised or timed out. UI thread only."""
        self._scanner_ready = False
        self._show_scanner_status(
            kit.LIGHT_ERROR,
            "Scanner check failed",
            f"{message}. Click Refresh to try again.",
        )
        self._scan_button.set_sensitive(False)
        self._preview_button.set_sensitive(False)

    def is_checking_scanner(self):
        """True while a Refresh probe is running."""
        return self._scanner_check_running

    def _on_refresh(self, button):
        """Check for the scanner again, on a worker thread (issue #176).

        One scanner user at a time. While this pane, the preview window
        or a Scan Jobs run is scanning, Refresh is refused with a toast
        and nothing runs. Otherwise the check holds
        ``jobs.SCANNER_LOCK`` while ``scanimage -L`` runs, and Start
        Scan and Preview stay off until it answers: with the UI thread
        free, they could otherwise start a scan alongside the check.
        """
        if self._scanner_check_running:
            return
        preview_busy = (
            self._preview_window is not None and self._preview_window.is_busy()
        )
        if (
            self.is_busy()
            or preview_busy
            or not jobs.SCANNER_LOCK.acquire(blocking=False)
        ):
            kit.show_toast(self, REFRESH_BUSY_TEXT)
            return
        self._scanner_check_running = True
        self._refresh_button.set_sensitive(False)
        self._scan_button.set_sensitive(False)
        self._preview_button.set_sensitive(False)
        self._show_scanner_status(kit.LIGHT_IDLE, "Checking…")
        probe = create_scanner_probe()

        def run_probe():
            result, reason = None, None
            try:
                result = probe()
            except Exception as error:
                reason = str(error) or type(error).__name__
            finally:
                jobs.SCANNER_LOCK.release()
            GLib.idle_add(self._finish_refresh, result, reason)

        threading.Thread(target=run_probe, name="scanner-refresh", daemon=True).start()

    def _finish_refresh(self, result, failure_reason):
        """Show a Refresh probe's outcome on the UI thread."""
        self._scanner_check_running = False
        self._refresh_button.set_sensitive(True)
        if result is None:
            self.apply_scanner_check_failure(
                startup.describe_failure("Scanner", failure_reason)
            )
        else:
            self.apply_scanner_result(result)
        return GLib.SOURCE_REMOVE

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

    def apply_output_depths(self, depth_ids):
        """Offer the depths the venv probe found (issue #176). UI thread only.

        Rebuilds the Output Bit Depth list when it changed, then
        restores the saved ``depth_index`` (a saved 48/64-bit choice
        was clamped while only 8/16-bit were offered, but never
        overwritten). Without settings, the selected depth is kept when
        it is still offered. Unknown ids are ignored; nothing is saved.
        """
        depth_ids = [depth_id for depth_id in depth_ids if depth_id in depth.DEPTH_LABELS]
        if not depth_ids:
            depth_ids = list(depth.ALWAYS_AVAILABLE_DEPTHS)
        if depth_ids == self._depth_ids:
            return
        previous_id = getattr(self, "_depth_id", "8")
        self._loading = True
        try:
            self._depth_ids = depth_ids
            depth_model = Gtk.StringList()
            for depth_id in depth_ids:
                depth_model.append(depth.DEPTH_LABELS.get(depth_id, depth_id))
            self._depth_row.set_model(depth_model)
            if self._settings is not None:
                index = self._get_saved_depth_index()
            elif previous_id in depth_ids:
                index = depth_ids.index(previous_id)
            else:
                index = 0
            self._depth_row.set_selected(index)
        finally:
            self._loading = False
        self._sync_depth_id()

    def _get_saved_depth_index(self):
        """The saved ``depth_index``, clamped into the offered list."""
        depth_index = int(self._settings.get("depth_index", 0) or 0)
        return min(max(depth_index, 0), len(self._depth_ids) - 1)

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
            self._depth_row.set_selected(self._get_saved_depth_index())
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
        """Ask where the scan file is saved (a save dialog, issue #255)."""
        kit.choose_files(
            self,
            kit.SAVE,
            "Choose scan output location",
            self._on_output_chosen,
            filters=[kit.file_filter("TIFF files", "*.tiff", "*.tif")],
            folder=self._remembered_folder("last_output_dir"),
            name="lumenosity_scan.tiff",
        )

    def _on_output_chosen(self, files):
        """The save dialog's answer: the scan output path.

        The dialog already asked before replacing an existing file, so
        the next scan may write it (issue #286).
        """
        path = files[0].get_path()
        if path:
            self._output_path_label.set_text(path)
            self._output_path = path
            self._output_confirmed = True
            if self._settings is not None:
                self._settings.set("last_output_dir", str(Path(path).parent))
            kit.show_toast(self, f"Scans will be saved as {Path(path).name}")

    def _on_batch_changed(self, row):
        """Persist the batch-name field (issue #105)."""
        if not self._loading and self._settings is not None:
            self._settings.set("batch_name", row.get_text())

    # --- single scan (Start Scan) -----------------------------------------

    def can_scan(self):
        """True while ``Start Scan`` is enabled: the readiness gate Ctrl+S keeps (issue #257)."""
        return self._scan_button.get_sensitive()

    def start_scan(self):
        """Start a scan exactly as ``Start Scan`` does (Ctrl+S; issue #257)."""
        self._on_scan(None)

    def can_preview(self):
        """True while ``Preview`` is enabled: the readiness gate Ctrl+P keeps (issue #257)."""
        return self._preview_button.get_sensitive()

    def start_preview(self):
        """Preview exactly as ``Preview`` does (Ctrl+P; issue #257)."""
        self._on_preview(None)

    def _on_scan(self, button):
        """Start the 8-bit scan (plus optional depth conversion)."""
        if self.is_busy():
            return  # one scan or scanner check at a time (issue #176)
        # Single-scanner contract: never scan while the preview
        # window's Test Scan / Scan Selected Exposures holds the
        # scanner (issue #55).
        if self._preview_window is not None and self._preview_window.is_busy():
            self._status_label.set_text(
                "The preview window is scanning — stop it first."
            )
            return
        # One scanner user at a time (issue #183): the same lock the
        # Queue's Scan Jobs and the preview window's scans hold. The
        # scan's worker releases it when the scan ends, however it ends.
        if not jobs.SCANNER_LOCK.acquire(blocking=False):
            self._status_label.set_text(jobs.SCANNER_BUSY_ERROR)
            return
        try:
            self._begin_scan()
        except Exception as exc:
            # The worker never started, so nothing else would free the
            # scanner: every scan in the app would be refused until a
            # restart, and this page would stay busy.
            jobs.SCANNER_LOCK.release()
            self._scan_error(str(exc) or type(exc).__name__)

    def _begin_scan(self):
        """Set up Start Scan and start its worker; the caller holds the lock.

        The worker owns ``jobs.SCANNER_LOCK`` once it has started and
        releases it when the scan ends. If this raises, the worker never
        started and the caller releases the lock (issue #183).
        """
        self._scan_running = True
        self._banner.clear(SCAN_ACTION)  # a new try: its last error is over
        self._scan_button.set_sensitive(False)
        self._preview_button.set_sensitive(False)
        self._status_label.set_text(SCANNING_TEXT)
        self._start_progress()
        kit.report_activity(
            self, SCAN_ACTION, kit.ACTIVITY_SCANNER, SCANNING_TEXT, True
        )
        kit.show_toast(self, "Scan started — follow the progress below")

        # Parse settings
        res_map = {0: 400, 1: 800, 2: 1600, 3: 3200}
        resolution = res_map.get(self._res_row.get_selected(), 400)

        source = "Transparency Unit" if self._source_row.get_selected() == 1 else "Flatbed"
        film_type = None
        if source == "Transparency Unit":
            film_type = "Negative Film" if self._film_row.get_selected() == 0 else "Positive Film"

        chosen = getattr(self, "_output_path", "/tmp/lumenosity_scan.tiff")
        depth_id = getattr(self, "_depth_id", "8")
        batch = sanitize_batch_name(self._batch_row.get_text())

        # The first scan after a save-dialog choice may write that file
        # (the dialog asked); later scans never overwrite (issue #286).
        reuse_chosen, self._output_confirmed = self._output_confirmed, False

        # Run in a background thread so the GUI doesn't freeze
        def do_scan():
            try:
                if batch:
                    # Named batch (issue #105): outputs land in a
                    # <batch>/ folder as <batch>_NNN.tiff, one index
                    # per scan, reserved here in the worker at the
                    # moment the output is written. The counter first
                    # moves past what the folder already holds, so
                    # files Scan Jobs wrote are never overwritten (#193).
                    folder = Path(chosen).parent / batch
                    jobs.seed_batch_counter(
                        self._settings
                        if self._settings is not None
                        else self._batch_counters,
                        batch,
                        folder,
                    )
                    index = self._reserve_batch_index(batch)
                    base = batch_base_name(batch, index)
                    folder.mkdir(parents=True, exist_ok=True)
                    final_target = str(folder / f"{base}.tiff")
                    scan_target = (
                        final_target
                        if depth_id == "8"
                        else str(folder / f"{base}_capture8.tiff")
                    )
                else:
                    # At depth 8 the scan writes the chosen file; deeper,
                    # the 8-bit capture keeps a _capture8 name beside the
                    # deep file. A file an earlier scan wrote is never
                    # replaced: the scan takes the next free <stem>_NNN
                    # name, picked here in the worker when the output is
                    # written (issue #286).
                    scan_target, final_target = jobs.free_scan_paths(
                        chosen, depth_id, reuse_chosen
                    )
                result = scan_8bit(
                    output_path=scan_target,
                    resolution=resolution,
                    source=source,
                    film_type=film_type,
                    timeout=600,
                )
                if depth_id == "8":
                    done = (self._scan_complete, result)
                else:
                    # Conversion never runs on the UI thread and
                    # convert_depth never raises.
                    conversion = depth.convert_depth(
                        scan_target, final_target, depth_id
                    )
                    done = (self._depth_scan_complete, result, conversion)
            except Exception as e:  # ScannerNotReady, AcquisitionError, OSError, …
                # Any error, expected or not, ends in "Scan failed:", so
                # the page never stays busy after its worker has gone.
                done = (self._scan_error, str(e) or type(e).__name__)
            finally:
                jobs.SCANNER_LOCK.release()
            # The page hears the scan ended only once the scanner is
            # free (issue #183), so a click on the finished scan's
            # status can never be turned away as busy.
            GLib.idle_add(*done)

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

    def _scan_finished(self):
        """Leave the busy scan state; re-enable the scan controls."""
        self._scan_running = False
        self._stop_progress()
        self._scan_button.set_sensitive(self._scanner_ready)
        self._preview_button.set_sensitive(self._scanner_ready)
        kit.report_activity(self, SCAN_ACTION, kit.ACTIVITY_SCANNER, "", False)

    def _scan_complete(self, result):
        """Handle a successful scan (depth "8" — today's behavior)."""
        self._scan_finished()
        size_mb = result.get("file_size", 0) / (1024 * 1024)
        self._status_label.set_text(
            f"Scan complete: {result['output_path']} "
            f"({size_mb:.1f} MiB in {result['duration']:.1f}s)"
        )
        self._scan_result = result
        kit.show_toast(self, "Scan complete")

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
        self._scan_finished()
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
            kit.show_toast(self, "Scan complete")

            root = self.get_ancestor(Gtk.Window)
            if root and hasattr(root, "on_scan_complete"):
                root.on_scan_complete(chosen)
        else:
            self._status_label.set_text(f"Scan captured (8-bit) at {capture_path}")
            self._banner.show(
                f"The depth conversion failed: {conversion.get('error')}",
                DEPTH_FAILED_NEXT_STEP.format(capture=capture_path),
                action=SCAN_ACTION,
            )

    def _scan_error(self, error_msg):
        """Handle a scan failure: a banner with the next step (issue #255)."""
        self._scan_finished()
        self._status_label.set_text("")
        self._banner.show(
            f"Scan failed: {error_msg}", SCAN_FAILED_NEXT_STEP, action=SCAN_ACTION
        )

    # --- preview window (issue #55) --------------------------------------

    def is_busy(self):
        """True while Start Scan, Preview or a Refresh scanner check runs.

        The Refresh check counts (issue #176): ``scanimage -L`` is using
        the scanner until it answers, so the preview window (whose busy
        provider this is) must not start a scan meanwhile.
        """
        return self._preview_running or self._scan_running or self._scanner_check_running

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
                self, "_output_path", "/tmp/lumenosity_scan.tiff"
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
            # The preview window's toasts reach the MAIN window's
            # overlay through its transient parent (kit.show_toast,
            # issue #255) — no second overlay (issue #56).
            root = self.get_ancestor(Gtk.Window)
            if root is not None:
                window.set_transient_for(root)
            self._preview_window = window
        self._preview_window.set_scan_config(self._scan_config())
        return self._preview_window

    def _on_preview(self, button):
        """Preview: scan the whole platen into the preview window (Ctrl+P)."""
        if self.is_busy():
            return
        window = self._get_preview_window()
        if window.is_busy():
            self._status_label.set_text(
                "The preview window is scanning — stop it first."
            )
            return
        # One scanner user at a time (issue #183), as in _on_scan.
        if not jobs.SCANNER_LOCK.acquire(blocking=False):
            self._status_label.set_text(jobs.SCANNER_BUSY_ERROR)
            return
        try:
            self._begin_preview(window)
        except Exception as exc:
            # The worker never started: free the scanner here (as in
            # _on_scan) and leave the page usable.
            jobs.SCANNER_LOCK.release()
            self._preview_failed(str(exc) or type(exc).__name__)

    def _begin_preview(self, window):
        """Set up Preview and start its worker; the caller holds the lock.

        Same ownership as :meth:`_begin_scan`: the started worker
        releases ``jobs.SCANNER_LOCK``; if this raises, the caller does.
        """
        window.present()

        config = self._scan_config()
        quality = getattr(self, "_preview_quality", "detailed")

        self._preview_running = True
        self._banner.clear(PREVIEW_ACTION)  # a new try: its last error is over
        window.clear_preview_error()
        self._scan_button.set_sensitive(False)
        self._preview_button.set_sensitive(False)
        self._status_label.set_text(PREVIEW_SCANNING_TEXT)
        self._start_progress()
        kit.report_activity(
            self, PREVIEW_ACTION, kit.ACTIVITY_SCANNER, PREVIEW_SCANNING_TEXT, True
        )
        kit.show_toast(self, "Preview scan started")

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
                done = (self._preview_done, result)
            except Exception as exc:  # ScannerNotReady, AcquisitionError, …
                done = (self._preview_failed, str(exc))
            finally:
                jobs.SCANNER_LOCK.release()
            GLib.idle_add(*done)  # only once the scanner is free (#183)

        threading.Thread(target=do_preview, daemon=True).start()

    def _preview_finished(self):
        """Leave the busy preview state; re-enable the scan controls."""
        self._preview_running = False
        self._stop_progress()
        self._restore_scan_buttons()
        kit.report_activity(self, PREVIEW_ACTION, kit.ACTIVITY_SCANNER, "", False)

    def _preview_failed(self, message):
        """Honest failure: the page recovers, nothing is inferred.

        The Scan pane and the Preview window each show a banner with the
        next step (issue #255).
        """
        self._preview_finished()
        self._status_label.set_text("")
        problem = f"Preview scan failed: {message}"
        self._banner.show(problem, SCAN_FAILED_NEXT_STEP, action=PREVIEW_ACTION)
        if self._preview_window is not None:
            self._preview_window.show_preview_error(problem)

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
        """Hand finished scans to the window (issue #257, River R3).

        One scan becomes Convert's input; several wait in Jobs, and the
        window stays on Capture (``route_scan_outputs``).
        """
        if not paths:
            return
        root = self.get_ancestor(Gtk.Window)
        if root is not None and hasattr(root, "route_scan_outputs"):
            root.route_scan_outputs(list(paths))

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
