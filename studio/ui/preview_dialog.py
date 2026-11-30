"""Preview window with selectable frames (GitHub issue #35).

The owner's headline feature: a modal preview window over the Scan
page. A fast native preview scan (``acquire.preview_scan``) of the
whole platen is shown; ``framedetect.detect_frames`` auto-detects the
individual exposures of a film strip; every frame is selectable
(overlay click or checklist row) and each selected frame scans to
ITS OWN file. Optionally a second pass is captured at a shifted
brightness and the two passes are auto-aligned and merged in
software (``hdr.merge_passes``) — one aligned file per frame, no more
misaligned SilverFast-style multi-exposure layers. The chosen output
depth (``depth.convert_depth``) applies per frame with the same
``_capture8`` convention as the Scan page.

Honesty rules (ADR-0006/0007, same as every other pane):

- Capture is 8-bit — the verified V550/epkowa limit; deeper output
  files are upconverted after the scan and the 8-bit captures stay
  on disk as ``*_capture8.tiff``.
- Multi-pass is brightness-shifted capture aligned and merged in
  SOFTWARE; the hardware has no multi-exposure mode.
- There is no infrared/ICE channel on this scanner path.

The preview TIFF is disposable (``~/.cache/pickle-negatives/
preview.tiff``) — it is a preview, not an original scan, and is
re-written on every Refresh. Frame scans and every pass/merge/depth
product are NEW files; nothing captured is ever modified in place,
and the pass files are kept on disk (never deleted).

Single-scanner contract: the Scan page disables its scan controls
while this dialog is open, and this dialog drives the scanner from
one background thread at a time (preview OR frame session, never
both). Stop (button or Escape) is honest like the Convert page's
Escape: the frame in progress finishes; the stop takes effect
between frames via ``scan_frames``' ``stop_check``.

Headless-testing seams (all covered by tests/test_preview_dialog.py):

- the four module-level pure functions ``px_to_mm``,
  ``mm_to_scan_area``, ``hit_test`` and ``format_frame_label``;
- the scanner/HDR/depth layers are reached through the module
  objects (``acquire``, ``framedetect``, ``hdr``, ``depth``) so
  tests monkeypatch them and NO test ever touches a real scanner;
- idle callbacks are wrapped so nothing touches widgets after the
  window is unrealized (``_destroyed`` guard).

Rendering note (verified fact): the frame rectangles are painted by
``FrameOverlay.do_snapshot`` (GTK4 snapshot API). The plan sketched a
cairo ``set_draw_func``, but this system's PyGObject lacks the cairo
foreign-struct converter (no python3-gi-cairo), so that API cannot
work here — see ``FrameOverlay``'s docstring.

Issue: https://github.com/NRC2021/pickle-negatives/issues/35

Run from the repo root:

    python3 -m unittest tests.test_preview_dialog -v
"""

import os
import threading
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")
gi.require_version("Graphene", "1.0")
gi.require_version("Gsk", "4.0")

from gi.repository import Adw, Gdk, GdkPixbuf, GLib, Graphene, Gsk, Gtk

from .. import acquire, depth, framedetect, hdr

#: Disposable preview cache location. The preview is NOT an original
#: scan; it is rewritten on every refresh.
PREVIEW_DIR = Path.home() / ".cache" / "pickle-negatives"
PREVIEW_FILE = PREVIEW_DIR / "preview.tiff"

#: The preview image is displayed at most this many pixels on its
#: long edge (fits the 900x700 window without horizontal scroll).
DISPLAY_LONG_EDGE_PX = 800

#: Selection fill for detected frames, matching the libadwaita accent.
SELECTED_FILL = (53 / 255.0, 132 / 255.0, 225 / 255.0, 0.35)
SELECTED_BORDER = (53 / 255.0, 132 / 255.0, 225 / 255.0, 1.0)
UNSELECTED_BORDER = (0.5, 0.5, 0.5, 1.0)

#: Progress-bar pulse interval while busy, milliseconds.
PULSE_INTERVAL_MS = 120

#: mm per inch — the px<->mm conversions below.
MM_PER_INCH = 25.4


def _set_accessible_label(widget, label):
    """Best-effort screen-reader label for a widget (issue #8).

    Copied from ``studio/ui/scan_page.py`` — update_property is the
    GTK4 way to announce a control, but PyGObject builds vary, so a
    failure is ignored rather than fatal.
    """
    try:
        widget.update_property([Gtk.AccessibleProperty.LABEL], [label])
    except Exception:
        pass


def px_to_mm(box, dpi):
    """Preview-pixel box to platen millimetres.

    ``box`` is a ``{"x0", "y0", "x1", "y1"}`` dict in preview pixels
    (the shape ``framedetect.detect_frames`` returns); ``dpi`` is
    either a single float applied to both axes or an
    ``(xdpi, ydpi)`` pair (the shape ``acquire.preview_scan``
    reports). Returns ``(left, top, width, height)`` in mm via
    ``mm = px * 25.4 / dpi``.
    """
    try:
        xdpi = float(dpi[0])
        ydpi = float(dpi[1])
    except (TypeError, ValueError, IndexError):
        xdpi = ydpi = float(dpi)

    def mm(value, axis_dpi):
        return float(value) * MM_PER_INCH / axis_dpi

    left = mm(box["x0"], xdpi)
    top = mm(box["y0"], ydpi)
    width = mm(box["x1"] - box["x0"], xdpi)
    height = mm(box["y1"] - box["y0"], ydpi)
    return (left, top, width, height)


def mm_to_scan_area(mm_box):
    """Clamp an mm box into the platen; return a clean float 4-tuple.

    Uses ``acquire.PLATEN_MAX_X_MM`` / ``PLATEN_MAX_Y_MM`` (imported,
    never hardcoded). Slightly-out boxes are pulled into bounds; the
    result is ``(left, top, width, height)`` of floats.
    """
    left, top, width, height = (float(v) for v in mm_box)
    c_left = min(max(left, 0.0), acquire.PLATEN_MAX_X_MM)
    c_top = min(max(top, 0.0), acquire.PLATEN_MAX_Y_MM)
    c_right = min(max(left + width, 0.0), acquire.PLATEN_MAX_X_MM)
    c_bottom = min(max(top + height, 0.0), acquire.PLATEN_MAX_Y_MM)
    return (c_left, c_top, c_right - c_left, c_bottom - c_top)


def hit_test(frames, x, y):
    """Index of the first frame containing the preview-px point.

    A point on a frame's top/left edge hits (inclusive); the
    bottom/right edge belongs to the next frame or misses
    (exclusive), so adjacent frames never double-toggle. Returns
    ``None`` when no frame contains the point.
    """
    for index, frame in enumerate(frames):
        if frame["x0"] <= x < frame["x1"] and frame["y0"] <= y < frame["y1"]:
            return index
    return None


def format_frame_label(index, mm_box):
    """Checklist title for one frame: "Frame 1 — 36.5 × 24.0 mm"."""
    _left, _top, width, height = mm_box
    return f"Frame {index} — {width:.1f} × {height:.1f} mm"


def _insert_suffix(path, suffix):
    """Insert ``suffix`` before the extension (``a.tiff`` → ``a_suffix.tiff``)."""
    text = str(path)
    stem, dot, ext = text.rpartition(".")
    if dot:
        return f"{stem}{suffix}.{ext}"
    return f"{text}{suffix}"


class FrameOverlay(Gtk.Widget):
    """Transparent overlay painting the frame rectangles over the preview.

    Render API note (verified fact, recorded for the plan): the plan
    sketched a ``Gtk.DrawingArea`` draw function painted via cairo, but
    this system's PyGObject ships without the cairo foreign-struct
    converter (the ``python3-gi-cairo`` package is absent), so any
    ``set_draw_func`` callback dies with "Couldn't find foreign
    struct converter for 'cairo.Context'" — verified live. The
    GTK4-native, cairo-free equivalent renders the same visuals:
    the ``do_snapshot`` vfunc with ``Gtk.Snapshot``
    ``append_color``/``append_border`` (``Gsk.RoundedRect``). Same
    colors, same semantics; a local rendering swap, not a plan-level
    change.
    """

    def __init__(self, dialog):
        super().__init__()
        self._dialog = dialog

    def do_snapshot(self, snapshot):
        dialog = self._dialog
        frames = dialog._frames
        preview_size = dialog._preview_px_size
        display_size = dialog._displayed_size
        if not frames or not preview_size or not display_size:
            return
        preview_w, preview_h = preview_size
        display_w, display_h = display_size
        if preview_w <= 0 or preview_h <= 0 or display_w <= 0 or display_h <= 0:
            return
        scale_x = display_w / float(preview_w)
        scale_y = display_h / float(preview_h)

        for frame in frames:
            x = frame["x0"] * scale_x
            y = frame["y0"] * scale_y
            w = (frame["x1"] - frame["x0"]) * scale_x
            h = (frame["y1"] - frame["y0"]) * scale_y
            rect = Graphene.Rect().init(x, y, w, h)
            if frame.get("selected"):
                snapshot.append_color(Gdk.RGBA(*SELECTED_FILL), rect)
                outline = Gsk.RoundedRect()
                outline.init_from_rect(rect, 0.0)
                border = Gdk.RGBA(*SELECTED_BORDER)
                snapshot.append_border(outline, [2.0] * 4, [border] * 4)
            else:
                outline = Gsk.RoundedRect()
                outline.init_from_rect(rect, 0.0)
                gray = Gdk.RGBA(*UNSELECTED_BORDER)
                snapshot.append_border(outline, [1.0] * 4, [gray] * 4)


class PreviewDialog(Gtk.Window):
    """Preview window: auto-detected, individually selectable frames.

    Constructor takes ``settings`` (a ``studio.settings.Settings``-like
    object or None) and ``scan_options`` — a dict with the Scan page's
    current settings: ``resolution`` (int), ``source``
    ("Flatbed"|"Transparency Unit"), ``film_type`` (str|None),
    ``depth_id`` (str) and ``output_path`` (str). The caller makes the
    dialog transient for the main window and ``present()``s it; a
    preview refresh is queued to run as soon as the main loop turns.
    """

    def __init__(self, settings=None, scan_options=None):
        super().__init__(title="Preview — Select Frames")
        self.set_default_size(900, 700)
        self.set_modal(True)

        self._settings = settings
        self._scan_options = dict(scan_options or {})
        self._loading = False    # suppress save-on-restore
        self._destroyed = False  # idle callbacks no-op after close
        self._busy = False       # a preview refresh is running
        self._session_running = False  # a frame-scan session is running
        self._stop_requested = False
        self._pulse_source = None

        # Preview state.
        self._frames = []           # [{"x0","y0","x1","y1","mm","selected"}]
        self._preview_px_size = None  # (width, height) preview px
        self._preview_dpi = None      # (xdpi, ydpi)
        self._displayed_size = None   # (width, height) displayed px
        self._frame_rows = []         # [{"row", "check"}] per frame
        self._all_row = None
        self._none_row = None

        self._build_ui()
        self._apply_settings()

        # Escape: stop a running session honestly, otherwise close.
        key_controller = Gtk.EventControllerKey()
        key_controller.connect("key-pressed", self._on_key_pressed)
        self.add_controller(key_controller)

        # Mark the dialog dead for queued idle callbacks as soon as it
        # closes, so worker threads can never touch dead widgets.
        self.connect("close-request", self._on_close_request)
        self.connect("unrealize", self._on_unrealized)

        # A preview refresh runs on open (idle-queued: it only fires
        # once the caller presents the dialog and the main loop runs).
        self._idle_add(self._refresh_preview)

    def do_dispose(self):
        """Widget teardown: freeze every queued idle callback.

        close-request/unrealize cover a presented window; dispose is
        the last-line guard for every other teardown path.
        """
        self._destroyed = True
        Gtk.Window.do_dispose(self)

    # --- construction ---------------------------------------------------

    def _build_ui(self):
        header = Adw.HeaderBar()
        self.set_titlebar(header)

        self._refresh_button = Gtk.Button(label="Refresh Preview")
        self._refresh_button.set_tooltip_text(
            "Scan a fresh preview of the whole platen and re-detect frames"
        )
        _set_accessible_label(self._refresh_button, "Refresh preview")
        self._refresh_button.connect("clicked", self._on_refresh_clicked)
        header.pack_start(self._refresh_button)

        self._detect_button = Gtk.Button(label="Detect Frames")
        self._detect_button.set_tooltip_text(
            "Re-run frame detection on the current preview (no new scan)"
        )
        _set_accessible_label(self._detect_button, "Detect frames")
        self._detect_button.connect("clicked", self._on_detect_clicked)
        header.pack_start(self._detect_button)

        self._scan_button = Gtk.Button(label="Scan Selected Frames…")
        self._scan_button.add_css_class("suggested-action")
        self._scan_button.add_css_class("pill")
        self._scan_button.set_tooltip_text(
            "Scan every selected frame to its own file "
            f"({depth.DEPTH_NOTE})"
        )
        _set_accessible_label(self._scan_button, "Scan selected frames")
        self._scan_button.connect("clicked", self._on_scan_selected_clicked)
        header.pack_end(self._scan_button)

        self._stop_button = Gtk.Button(label="Stop")
        self._stop_button.set_sensitive(False)
        self._stop_button.set_tooltip_text(
            "Stop after the frame in progress (the current scan finishes)"
        )
        _set_accessible_label(self._stop_button, "Stop the frame scans")
        self._stop_button.connect("clicked", self._on_stop_clicked)
        header.pack_end(self._stop_button)

        # --- body ---
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        body.set_margin_top(12)
        body.set_margin_bottom(12)
        body.set_margin_start(12)
        body.set_margin_end(12)
        self.set_child(body)

        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scroll.set_vexpand(True)
        body.append(scroll)

        # Overlay: the preview picture with a transparent widget on
        # top painting the frame rectangles; a click toggles the frame
        # under the cursor. (FrameOverlay renders via do_snapshot —
        # see its class docstring for why not a cairo draw func.)
        self._overlay = Gtk.Overlay()
        self._picture = Gtk.Picture()
        self._picture.set_can_shrink(True)
        self._overlay.set_child(self._picture)

        self._overlay_area = FrameOverlay(self)
        self._overlay_area.set_halign(Gtk.Align.FILL)
        self._overlay_area.set_valign(Gtk.Align.FILL)
        self._overlay.add_overlay(self._overlay_area)

        click = Gtk.GestureClick()
        click.connect("pressed", self._on_overlay_pressed)
        self._overlay_area.add_controller(click)

        scroll.set_child(self._overlay)

        # --- frame checklist ---
        self._frames_group = Adw.PreferencesGroup(
            title="Frames",
            description="Each selected exposure scans to its own file.",
        )
        body.append(self._frames_group)
        self._rebuild_frame_checklist()

        # --- multi-pass capture ---
        multi_group = Adw.PreferencesGroup(title="Multi-pass Capture")
        body.append(multi_group)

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
            "Multi-pass capture: brightness-shifted passes, auto-aligned "
            "and merged in software"
        )
        _set_accessible_label(
            self._multi_switch, "Multi-pass capture, auto-align and merge"
        )
        self._multi_switch.connect("notify::active", self._on_multi_toggled)
        multi_group.add(self._multi_switch)

        adjustment = Gtk.Adjustment(
            value=-40, lower=-100, upper=100,
            step_increment=5, page_increment=25, page_size=0,
        )
        self._offset_row = Adw.SpinRow(
            title="Extra-pass brightness offset",
        )
        self._offset_row.set_adjustment(adjustment)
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
        multi_group.add(self._offset_row)

        # --- status + progress ---
        self._status_label = Gtk.Label(label="Refreshing preview…")
        self._status_label.set_wrap(True)
        self._status_label.set_xalign(0.0)
        body.append(self._status_label)

        self._progress_bar = Gtk.ProgressBar()
        self._progress_bar.set_visible(False)
        body.append(self._progress_bar)

    def _apply_settings(self):
        """Restore multi-pass preferences (issue #35, _loading guard)."""
        if self._settings is None:
            self._offset_row.set_sensitive(False)
            return
        self._loading = True
        try:
            enabled = bool(self._settings.get("multiexposure_enabled", False))
            offset = int(self._settings.get("multiexposure_offset", -40) or -40)
            self._multi_switch.set_active(enabled)
            self._offset_row.set_value(max(-100, min(100, offset)))
        finally:
            self._loading = False
        self._offset_row.set_sensitive(self._multi_switch.get_active())

    # --- idle plumbing ---------------------------------------------------

    def _idle_add(self, callback, *args):
        """Queue an idle callback that no-ops once the dialog is closed."""

        def _cb():
            if self._destroyed:
                return GLib.SOURCE_REMOVE
            callback(*args)
            return GLib.SOURCE_REMOVE

        GLib.idle_add(_cb)

    def _on_close_request(self, window):
        """The window is closing: freeze every queued idle callback."""
        self._destroyed = True
        return False  # allow the close to proceed

    def _on_unrealized(self, widget):
        """Belt and braces: widgets are gone, freeze idle callbacks."""
        self._destroyed = True

    def _on_key_pressed(self, controller, keyval, keycode, state):
        """Escape stops a running session, otherwise closes the dialog."""
        if keyval == Gdk.KEY_Escape:
            if self._session_running:
                self.request_stop()
            else:
                self.close()
            return True
        return False

    # --- busy state ------------------------------------------------------

    def _set_busy(self, busy):
        """Show/hide the pulsing progress bar."""
        self._busy = busy
        self._progress_bar.set_visible(busy)
        if busy:
            self._progress_bar.pulse()
            if self._pulse_source is None:
                self._pulse_source = GLib.timeout_add(
                    PULSE_INTERVAL_MS, self._pulse_tick
                )
        elif self._pulse_source is not None:
            GLib.source_remove(self._pulse_source)
            self._pulse_source = None

    def _pulse_tick(self):
        if self._destroyed or not self._busy:
            self._pulse_source = None
            return GLib.SOURCE_REMOVE
        self._progress_bar.pulse()
        return GLib.SOURCE_CONTINUE

    def _set_status_text(self, text):
        self._status_label.set_text(text)

    # --- frame checklist -------------------------------------------------

    def _rebuild_frame_checklist(self):
        """Rebuild the All/None rows and one row per detected frame."""
        for entry in self._frame_rows:
            self._frames_group.remove(entry["row"])
        if self._all_row is not None:
            self._frames_group.remove(self._all_row)
            self._frames_group.remove(self._none_row)
        self._frame_rows = []
        self._all_row = None
        self._none_row = None

        self._all_row = Adw.ActionRow(
            title="All", subtitle="Select every detected frame"
        )
        self._all_row.set_activatable(True)
        self._all_row.set_tooltip_text("Select every detected frame")
        self._all_row.connect("activated", self._on_all_activated)
        self._frames_group.add(self._all_row)

        self._none_row = Adw.ActionRow(
            title="None", subtitle="Deselect every frame"
        )
        self._none_row.set_activatable(True)
        self._none_row.set_tooltip_text("Deselect every frame")
        self._none_row.connect("activated", self._on_none_activated)
        self._frames_group.add(self._none_row)

        for index, frame in enumerate(self._frames):
            row = Adw.ActionRow(title=format_frame_label(index + 1, frame["mm"]))
            row.set_tooltip_text("Toggle this frame for scanning")
            check = Gtk.CheckButton()
            check.set_valign(Gtk.Align.CENTER)
            check.set_tooltip_text(format_frame_label(index + 1, frame["mm"]))
            _set_accessible_label(
                check, f"Select frame {index + 1} for scanning"
            )
            check.set_active(bool(frame.get("selected")))
            check.connect("toggled", self._make_frame_check_handler(index))
            row.add_suffix(check)
            self._frames_group.add(row)
            self._frame_rows.append({"row": row, "check": check})

    def _make_frame_check_handler(self, index):
        def handler(check):
            self._on_frame_check_toggled(index, check)

        return handler

    def _on_frame_check_toggled(self, index, check):
        """Checklist -> frame state -> overlay redraw."""
        if self._loading:
            return
        if 0 <= index < len(self._frames):
            self._frames[index]["selected"] = bool(check.get_active())
            self._overlay_area.queue_draw()

    def _on_all_activated(self, row):
        self._set_all_selected(True)

    def _on_none_activated(self, row):
        self._set_all_selected(False)

    def _set_all_selected(self, selected):
        self._loading = True
        try:
            for frame in self._frames:
                frame["selected"] = selected
            for entry in self._frame_rows:
                entry["check"].set_active(selected)
        finally:
            self._loading = False
        self._overlay_area.queue_draw()

    # --- overlay hit-test ------------------------------------------

    def _on_overlay_pressed(self, gesture, n_press, x, y):
        """Overlay click -> toggle the frame under the cursor."""
        if not self._frames or not self._preview_px_size or not self._displayed_size:
            return
        display_w, display_h = self._displayed_size
        preview_w, preview_h = self._preview_px_size
        if display_w <= 0 or display_h <= 0:
            return
        px = x * preview_w / float(display_w)
        py = y * preview_h / float(display_h)
        index = hit_test(self._frames, px, py)
        if index is not None:
            self._toggle_frame(index)

    def _toggle_frame(self, index):
        """Flip one frame's selection, syncing the checklist row."""
        frame = self._frames[index]
        frame["selected"] = not frame.get("selected", False)
        if 0 <= index < len(self._frame_rows):
            self._loading = True
            try:
                self._frame_rows[index]["check"].set_active(frame["selected"])
            finally:
                self._loading = False
        self._overlay_area.queue_draw()

    # --- multi-pass preferences ------------------------------------------

    def _on_multi_toggled(self, row, param):
        if not self._loading and self._settings is not None:
            self._settings.set("multiexposure_enabled", bool(row.get_active()))
        self._offset_row.set_sensitive(row.get_active())

    def _on_offset_changed(self, row, param):
        if not self._loading and self._settings is not None:
            self._settings.set("multiexposure_offset", int(row.get_value()))

    # --- preview refresh ---------------------------------------------------

    def _on_refresh_clicked(self, button):
        self._refresh_preview()

    def _refresh_preview(self):
        """Scan a fresh preview, then auto-detect frames. Runs on open."""
        if self._busy or self._session_running:
            return
        self._set_busy(True)
        self._refresh_button.set_sensitive(False)
        self._detect_button.set_sensitive(False)
        self._scan_button.set_sensitive(False)
        self._set_status_text("Scanning preview of the whole platen…")

        threading.Thread(target=self._refresh_worker, daemon=True).start()

    def _refresh_worker(self):
        """Background thread: run the (stubbed in tests) preview scan."""
        try:
            PREVIEW_DIR.mkdir(parents=True, exist_ok=True)
            result = acquire.preview_scan(str(PREVIEW_FILE))
            self._idle_add(self._preview_scan_done, result)
        except Exception as exc:  # ScannerNotReady, AcquisitionError, …
            self._idle_add(self._preview_scan_failed, str(exc))

    def _preview_scan_failed(self, message):
        """Honest failure: the dialog stays open, nothing is inferred."""
        self._set_busy(False)
        self._refresh_button.set_sensitive(True)
        self._detect_button.set_sensitive(self._preview_px_size is not None)
        self._scan_button.set_sensitive(True)
        self._set_status_text(f"Preview scan failed: {message}")

    def _preview_scan_done(self, result):
        """Idle callback: preview scan returned; load it and detect."""
        self._preview_px_size = (
            int(result.get("width") or 0),
            int(result.get("height") or 0),
        )
        dpi = result.get("dpi") or (400.0, 400.0)
        self._preview_dpi = (float(dpi[0]), float(dpi[1]))
        dpi_note = ""
        if result.get("dpi_assumed"):
            dpi_note = (
                " — the preview file carried no DPI tag, so 400 dpi is "
                "assumed for the frame geometry"
            )

        width, height = self._preview_px_size
        if width <= 0 or height <= 0:
            self._preview_scan_failed("the preview scan reported no image size")
            return

        scale = min(DISPLAY_LONG_EDGE_PX / float(max(width, height)), 1.0)
        display_w = max(1, int(round(width * scale)))
        display_h = max(1, int(round(height * scale)))
        try:
            pixbuf = GdkPixbuf.Pixbuf.new_from_file_at_scale(
                str(PREVIEW_FILE), display_w, display_h, True
            )
            texture = Gdk.Texture.new_for_pixbuf(pixbuf)
        except Exception as exc:
            self._preview_scan_failed(f"the preview image could not be loaded: {exc}")
            return
        self._picture.set_paintable(texture)
        self._displayed_size = (display_w, display_h)

        self._run_detection(dpi_note)

        self._set_busy(False)
        self._refresh_button.set_sensitive(True)
        self._detect_button.set_sensitive(True)
        self._scan_button.set_sensitive(True)

    # --- frame detection ---------------------------------------------------

    def _on_detect_clicked(self, button):
        self._run_detection("")

    def _run_detection(self, status_suffix=""):
        """Run frame detection on the preview file and rebuild state."""
        if self._preview_px_size is None:
            self._set_status_text("Refresh Preview first — no preview scan yet.")
            return
        detection = framedetect.detect_frames(str(PREVIEW_FILE))
        frames = []
        for box in detection.get("frames") or []:
            mm = px_to_mm(box, self._preview_dpi or (400.0, 400.0))
            frames.append(
                {
                    "x0": int(box["x0"]),
                    "y0": int(box["y0"]),
                    "x1": int(box["x1"]),
                    "y1": int(box["y1"]),
                    "mm": mm,
                    "selected": True,
                }
            )
        self._frames = frames
        self._rebuild_frame_checklist()
        self._overlay_area.queue_draw()

        if frames:
            self._set_status_text(
                f"{len(frames)} frames detected — click a frame in the "
                f"preview or its checkbox to unselect it{status_suffix}"
            )
        else:
            note = (
                detection.get("note")
                or detection.get("error")
                or "no inter-frame gaps found"
            )
            self._set_status_text(
                f"No frames detected ({note}) — adjust the strip placement "
                f"so the gaps between exposures are visible, then press "
                f"Detect Frames{status_suffix}"
            )

    # --- scan selected frames ----------------------------------------------

    def _on_scan_selected_clicked(self, button):
        """Validate selection, then run the per-frame scan session."""
        if self._session_running or self._busy:
            return
        selected = [f for f in self._frames if f.get("selected")]
        if not selected:
            self._set_status_text(
                "No frames selected — tick at least one frame (or click one "
                "in the preview) before scanning."
            )
            return

        output_path = self._scan_options.get("output_path") or (
            "/tmp/pickle_negatives_scan.tiff"
        )
        output = Path(output_path)
        frame_pattern = str(
            output.parent / f"{output.stem}_frame{{index:02d}}.tiff"
        )

        if self._multi_switch.get_active():
            passes = (0, int(self._offset_row.get_value()))
        else:
            passes = (0,)

        options = dict(self._scan_options)
        options["resolution"] = int(options.get("resolution") or 400)
        options["source"] = options.get("source") or "Flatbed"

        self._session_running = True
        self._stop_requested = False
        self._set_busy(True)
        self._stop_button.set_sensitive(True)
        self._refresh_button.set_sensitive(False)
        self._detect_button.set_sensitive(False)
        self._scan_button.set_sensitive(False)

        mm_boxes = [mm_to_scan_area(frame["mm"]) for frame in selected]
        total = len(mm_boxes)
        depth_id = self._scan_options.get("depth_id") or "8"

        threading.Thread(
            target=self._scan_session_worker,
            args=(mm_boxes, frame_pattern, passes, depth_id, options, total),
            daemon=True,
        ).start()

    def _scan_session_worker(
        self, mm_boxes, frame_pattern, passes, depth_id, options, total
    ):
        """Background thread: scan every frame, then merge/convert each.

        One sequential ``acquire.scan_frames`` call drives the only
        scanner (single-scanner contract); its ``stop_check`` consults
        our stop flag between frames, so Stop/Escape lets the frame
        in progress finish exactly like the Convert page's Escape.
        Merging and depth conversion run after the scans, in the same
        thread — a frame's failure never aborts the rest.
        """

        def on_frame_start(index, frame_total):
            self._idle_add(
                self._set_status_text, f"Scanning frame {index} of {frame_total}…"
            )

        def on_frame_done(index, frame_result):
            if frame_result.get("error"):
                self._idle_add(
                    self._set_status_text,
                    f"Frame {index} failed: {frame_result['error']}",
                )

        try:
            result = acquire.scan_frames(
                mm_boxes,
                frame_pattern,
                passes=passes,
                resolution=int(options.get("resolution") or 400),
                source=options.get("source") or "Flatbed",
                film_type=options.get("film_type"),
                on_frame_start=on_frame_start,
                on_frame_done=on_frame_done,
                stop_check=lambda: self._stop_requested,
            )
        except Exception as exc:
            result = {
                "frames": [],
                "stopped": False,
                "total": total,
                "completed": 0,
                "session_error": str(exc),
            }

        outputs = []
        errors = []
        for frame_result in result.get("frames") or []:
            index = frame_result.get("index")
            error = frame_result.get("error")
            files = frame_result.get("files") or []
            if error == "cancelled":
                continue
            if error:
                errors.append((index, error))
                continue
            if not files:
                errors.append((index, "the frame scan produced no files"))
                continue

            final_path = frame_pattern.format(index=index)
            if len(passes) != 1:
                merge = hdr.merge_passes(list(files), final_path)
                if not merge.get("success"):
                    errors.append(
                        (index, f"merge failed: {merge.get('error')}")
                    )
                    continue
            if depth_id != "8":
                # Same convention as the Scan page: the 8-bit product
                # is kept on disk with a _capture8 suffix and the deep
                # file takes the frame's final path. The 8-bit product
                # is only MOVED aside — its bytes are never modified.
                capture_path = _insert_suffix(final_path, "_capture8")
                try:
                    os.replace(final_path, capture_path)
                except OSError as exc:
                    errors.append(
                        (index, f"could not move the 8-bit capture aside: {exc}")
                    )
                    continue
                conversion = depth.convert_depth(
                    capture_path, final_path, depth_id
                )
                if not conversion.get("success"):
                    errors.append(
                        (
                            index,
                            f"depth conversion failed: "
                            f"{conversion.get('error')} — the 8-bit capture "
                            f"is preserved at {capture_path}",
                        )
                    )
                    continue
            outputs.append(final_path)

        self._idle_add(
            self._scan_session_done,
            outputs,
            errors,
            {
                "stopped": bool(result.get("stopped")),
                "total": total,
                "depth_id": depth_id,
                "multi_pass": len(passes) != 1,
                "session_error": result.get("session_error"),
            },
        )

    def _scan_session_done(self, outputs, errors, info):
        """Idle callback: the session ended — honest summary + routing."""
        self._session_running = False
        self._set_busy(False)
        self._stop_button.set_sensitive(False)
        self._refresh_button.set_sensitive(True)
        self._detect_button.set_sensitive(self._preview_px_size is not None)
        self._scan_button.set_sensitive(True)

        depth_id = info.get("depth_id") or "8"
        multi_pass = bool(info.get("multi_pass"))
        stopped = bool(info.get("stopped"))
        total = int(info.get("total") or 0)

        parts = []
        if outputs:
            if len(outputs) == 1:
                parts.append(f"1 frame scanned to {outputs[0]}")
            else:
                directory = os.path.dirname(str(outputs[0])) or "."
                parts.append(f"{len(outputs)} frames scanned to {directory}")
            if multi_pass:
                parts.append(
                    "multi-pass frames were brightness-shifted, "
                    "auto-aligned and merged in software (pass files kept)"
                )
            if depth_id != "8":
                parts.append(
                    f"output depth: {depth.DEPTH_LABELS.get(depth_id, depth_id)}; "
                    "the 8-bit captures are preserved as *_capture8.tiff"
                )
        else:
            parts.append("No frames were scanned")
        if stopped:
            parts.append(
                "stopped early — the frame in progress was allowed to finish"
            )
        if errors:
            first_index, first_message = errors[0]
            parts.append(
                f"{len(errors)} of {total} frame(s) failed — "
                f"frame {first_index}: {first_message}"
            )
        if info.get("session_error"):
            parts.append(f"session error: {info['session_error']}")

        self._set_status_text("; ".join(parts))

        # Routing: exactly one output feeds the Convert page like a
        # completed scan; several go to the Queue page (a batch of
        # frames is a queue, not a single conversion).
        self._route_outputs(outputs)

    def _root_window(self):
        """The main window this dialog serves, or None.

        The dialog is transient for the main window in production;
        plain ``get_ancestor`` would return the dialog ITSELF (it is
        a Gtk.Window), so the transient parent is tried first.
        """
        root = None
        try:
            root = self.get_transient_for()
        except Exception:
            root = None
        if root is None:
            root = self.get_ancestor(Gtk.Window)
        if root is self:
            return None
        return root

    def _route_outputs(self, paths):
        if not paths:
            return
        root = self._root_window()
        if root is None:
            return
        if len(paths) == 1:
            if hasattr(root, "on_scan_complete"):
                root.on_scan_complete(paths[0])
        elif hasattr(root, "handle_opened_files"):
            root.handle_opened_files(paths)

    # --- stop -------------------------------------------------------------

    def request_stop(self):
        """Ask the running session to stop (Stop button / Escape).

        The stop is honest like the Convert page's: the flag is
        consulted between frames, so the scan in progress finishes.
        """
        self._stop_requested = True
        self._set_status_text(
            "Stopping — the frame in progress will finish, then the "
            "session ends."
        )

    def _on_stop_clicked(self, button):
        self.request_stop()
