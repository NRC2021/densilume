"""SilverFast-style preview window (issue #55, ADR-0009).

A separate, non-modal preview window — "kinda like SilverFast but
more user friendly" — replacing the inline Scan-page preview (issue
#46; ADR-0009 amends ADR-0008). Left: the ``PreviewCanvas`` inside a
``Gtk.ScrolledWindow`` so the preview NEVER draws outside its
container. Top: tool toggle (Draw / Pan / Pick Color), zoom controls,
frame detection with a sensitivity scale, and saved frame layouts
(issue #102) — save the current exposure boxes under a name and load
them back in one click. Right: the exposure
list with "+ Add Exposure" and the ALWAYS-VISIBLE per-exposure
settings (brightness/contrast/multi-pass, histogram + levels, film
profile, sharpen, grain reduction, Smart Heal, white balance), then
Test Scan / Scan Selected Exposures… / Scan & Archive (issue #105) /
"Scan once, split into exposures" (issue #107) /
Stop. Bottom: a live RGB + mm readout and the exposure count.

Honesty rules (ADR-0006/0007/0008/0009, same as every other pane):

- Originals are NEVER modified. Every software adjustment runs on a
  NEW image/file; the 8-bit captures and pass files are preserved on
  disk and only ``*_adjusted.tiff`` products carry the adjustments.
- "Smart Heal" is SOFTWARE dust & scratch detection + repair — the
  V550 exposes no infrared channel (ADR-0006). NO "AI", NO "Digital
  ICE" claims anywhere.
- Film stock profiles are inspired by stock characteristics — never
  manufacturer data (``studio/filmprofiles.py``).
- The preview TIFF and the ``_test.tiff`` products are DISPOSABLE
  cache files, not original scans.
- "Scan once, split into exposures" (issue #107) is ONE capture plus
  plain cropping — no trademark, "AI", "ICE" or infrared claims.
  Per-exposure scanner brightness/contrast and multi-pass cannot
  apply in that mode (one capture / several captures needed) and the
  UI says so; the kept ``_splitsource`` capture is never modified.
- Multi-sampling (issue #106) is exactly what its label says: noise
  reduction by averaging N identical passes, aligned and averaged in
  software (the noise falls by about √N at N passes of scan time).
  It supersedes multi-pass per exposure and cannot apply in split
  mode (one capture cannot be multi-sampled).
- Saved frame layouts (issue #102) persist GEOMETRY only (the
  exposure boxes in millimetres) as small JSON records in
  ``~/.config/densilume/layouts/`` — per-exposure scan settings are
  never stored and no scan file is ever touched.

The scan settings (resolution/source/film-type/depth/output path/
batch name) come from the Scan page via ``set_scan_config``; scan
completion is reported through the ``on_scan_completed`` callback
(the Scan page routes outputs to Convert/Queue exactly as before).

Issue: https://github.com/NRC2021/densilume/issues/55

Run from the repo root:

    python3 -m unittest tests.test_preview_window -v
"""

import os
import threading
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")
gi.require_version("Pango", "1.0")

from gi.repository import Adw, Gdk, GdkPixbuf, Gtk, GLib, Pango

from PIL import Image

from .. import acquire, adjust, depth, filmprofiles, framedetect, hdr, layouts, ops, recipe
from .. import render
from ..adapters import get_all_adapters
from ..adapters.recovery import run_with_recovery
from ..export import (
    batch_base_name,
    export_scan,
    reserve_batch_index,
    sanitize_batch_name,
)
from .histogram_widget import HistogramWidget, clamp_levels
from .preview_canvas import (
    MM_PER_INCH,
    PREVIEW_DIR,
    PreviewCanvas,
    format_exposure_label,
    mm_to_scan_area_v2,
)

#: Window geometry and title (issue #55).
WINDOW_TITLE = "Preview — Densilume Studio"
WINDOW_WIDTH = 1280
WINDOW_HEIGHT = 800
SIDEBAR_WIDTH = 340

#: Default extra-pass brightness offset when settings are unavailable
#: (moved here from scan_page with the per-exposure flow).
DEFAULT_OFFSET = -40

#: Size of the box "+ Add Exposure" creates, in millimetres, centered
#: in the current view.
NEW_EXPOSURE_MM = (36.0, 24.0)

#: Dropdown suffix marking the built-in starter layouts (issue #102).
BUILT_IN_SUFFIX = " (built-in)"

#: Honest status for rename/delete attempts on a built-in — they are
#: module data, not user files (issue #102).
BUILT_IN_PROTECTED_STATUS = (
    "Built-in layouts can't be renamed or deleted — load it and use "
    "Save… to keep your own copy."
)

#: Test Scan products in the DISPOSABLE cache directory. The raw
#: capture is never adjusted in place; when the exposure sets software
#: adjustments the result is written to ``*_test.tiff`` and shown.
TEST_SCAN_CAPTURE = PREVIEW_DIR / "test_scan_capture.tiff"
TEST_SCAN_RESULT = PREVIEW_DIR / "scan_test.tiff"

#: The no-adjustments levels tuple (identity for ``adjust.levels``).
NO_LEVELS = (0, 1.0, 255)

#: "Scan once, split into exposures" (issue #107) — honest label and
#: trade-off. NO trademark, "AI", "ICE" or infrared wording.
SPLIT_SCAN_LABEL = "Scan once, split into exposures"
SPLIT_SCAN_TOOLTIP = (
    "One capture over the area covering all ticked exposures, then "
    "cropped per exposure. Scanner brightness/contrast and multi-pass "
    "are not applied in this mode."
)
#: Why the scanner-capture controls grey out while the option is on.
SPLIT_CAPTURE_TOOLTIP = (
    "Not applied in \"Scan once, split into exposures\" mode — "
    "brightness and contrast are scanner capture settings, and one "
    "capture covers every ticked exposure."
)
SPLIT_MULTIPASS_TOOLTIP = (
    "Not available in \"Scan once, split into exposures\" mode — "
    "multi-pass needs several captures of the same exposure."
)

#: Multi-sampling (issue #106): noise reduction by averaging N passes.
#: Honest label + trade-off. NO "AI", "ICE", "infrared" or trademark
#: wording anywhere.
MULTISAMPLE_TITLE = "Noise reduction by averaging"
#: Combo items ↔ the exposure dict's ``"multisample"`` value.
MULTISAMPLE_VALUES = (None, 2, 4, 8)
MULTISAMPLE_LABELS = ["Off", "2 passes", "4 passes", "8 passes"]
MULTISAMPLE_TOOLTIP = (
    "Noise reduction by averaging N passes: identical passes are "
    "aligned and averaged, the noise falls by about \u221aN (about half "
    "at 4 passes), and it costs N scanner passes of scan time. "
    "Capture stays 8-bit; the align and average are software."
)
#: Why the multi-pass controls grey out while multi-sampling is on.
MULTIPASS_SUPERSEDED_TOOLTIP = (
    "Multi-sampling supersedes multi-pass here: N identical passes are "
    "aligned and averaged instead of brightness-shifted passes."
)
#: Why the multi-sampling row greys out in split mode.
SPLIT_MULTISAMPLE_TOOLTIP = (
    "Not available in \"Scan once, split into exposures\" mode — "
    "multi-sampling needs several captures, and one capture cannot be "
    "multi-sampled."
)


def single_frame_output_pattern(directory, base):
    """One-frame ``acquire.scan_frames`` output pattern for a base name.

    ``scan_frames`` validates that its ``output_pattern`` contains an
    ``{index}`` field — ``acquire._frame_output_path`` formats the frame
    number into it and inserts the ``_pN`` pass suffix before the
    extension. One exposure per call means the frame number is always
    1, while the naming seam (issues #105/#106) fixes the files at
    ``<base>.tiff`` / ``<base>_pN.tiff`` — so the ``{index}`` field must
    render to NOTHING. ``{index!s:.0s}`` does exactly that: ``str(1)``
    truncated to zero characters (a format spec's precision is a
    string's maximum length). The pattern therefore passes
    ``scan_frames``' validation and the pass files land precisely on
    the naming seam, with no renaming step.
    """
    return os.path.join(str(directory), "{index!s:.0s}" + f"{base}.tiff")


def adjustment_steps(exposure):
    """Names of the software adjustments ``exposure`` sets, in order.

    Derived from the exposure's edit recipe
    (``recipe.exposure_to_recipe``, issue #71), so it always matches
    :func:`apply_exposure_adjustments`. The order is
    ``ops.CANONICAL_ORDER``: smart heal -> white balance -> film
    profile -> levels -> grain reduction -> sharpen. ``levels`` counts
    only when it differs from the identity ``(0, 1.0, 255)``, so an
    untouched exposure sets NO adjustments and NO ``_adjusted`` file is
    produced for it. Raises ValueError on invalid settings.
    """
    return ops.step_labels(recipe.exposure_to_recipe(exposure).ops)


def apply_exposure_adjustments(image, exposure):
    """Apply an exposure's software adjustments; return (image, steps).

    The exposure becomes an edit recipe (``recipe.exposure_to_recipe``)
    whose ops run through ``studio.render.render`` (issue #72). One op is
    rendered at a time here so this legacy scan path keeps its historical
    rounding between 8-bit steps; new whole-recipe consumers use LUT fusion.
    Output remains byte-identical to the pre-recipe code
    (``tests/test_exposure_golden.py``). Each step runs on a NEW image
    — the input is never mutated or closed (originals are sacred).
    Order is ``ops.CANONICAL_ORDER``:

    1. ``adjust.smart_heal`` when ``heal`` (with ``heal_sensitivity``)
    2. ``adjust.apply_white_balance`` when ``wb_gains``
    3. ``filmprofiles.apply_profile`` when ``profile``
    4. ``adjust.levels`` when ``levels`` differs from ``(0, 1.0, 255)``
    5. ``adjust.reduce_grain`` when ``grain > 0``
    6. ``adjust.unsharp_mask`` when ``sharpen > 0``

    Returns ``(new_image, steps)`` where ``steps`` lists the applied
    steps in order. With NO adjustments set the input image is
    returned alongside ``[]`` and the caller writes NO file. Invalid
    settings raise ValueError before any step runs.
    """
    exposure_recipe = recipe.exposure_to_recipe(exposure)
    current = image
    steps = []
    for op in exposure_recipe.ops:
        current, applied = render.render(current, recipe.Recipe(ops=[op]))
        steps.extend(applied)
    return current, steps


def write_adjusted_outputs(exposure, capture_path, adjusted_image, adjusted_path, steps):
    """Write the capture's recipe sidecar and the ``_adjusted`` TIFF (issue #74).

    The sidecar ``<capture>.densilume.json`` is a NEW file; the capture
    is only read (to hash it). It is written when ``steps`` is non-empty,
    or when a sidecar from an earlier capture of the same name exists
    (rewritten so it never describes a previous capture). With steps,
    ``adjusted_path`` is written with an ImageDescription naming the
    recipe hash. Returns ``(sidecar_path_or_None, error_or_None)``; a
    sidecar failure never stops the adjusted file.
    """
    existing = recipe.sidecar_path(capture_path)
    if not steps and not existing.is_file():
        return None, None
    sidecar, error = None, None
    try:
        rec = recipe.exposure_to_recipe(
            exposure, source=recipe.source_from_file(capture_path)
        )
        sidecar = recipe.save_sidecar(rec, capture_path)
    except OSError as exc:
        # Unreadable capture or unwritable folder: keep the adjusted
        # file; its description still names the settings' hash.
        rec = recipe.exposure_to_recipe(exposure)
        error = f"settings not saved: {exc}"
    if steps:
        adjusted_image.save(
            adjusted_path, format="TIFF", description=recipe.image_description(rec)
        )
    return sidecar, error


def _source_bounds(source):
    """Source-aware scan-area bounds for mm clamping (never hardcoded)."""
    if source == "Transparency Unit":
        return (acquire.TPU_MAX_X_MM, acquire.TPU_MAX_Y_MM)
    return (acquire.PLATEN_MAX_X_MM, acquire.PLATEN_MAX_Y_MM)


def _built_in_layout(name):
    """The built-in layout dict named ``name`` (issue #102).

    Raises ``ValueError`` when no built-in carries that name — the
    same contract as ``layouts.load_layout`` — so the load path
    treats user and built-in layouts identically.
    """
    for entry in layouts.built_in_layouts():
        if entry["name"] == name:
            return entry
    raise ValueError(f"built-in layout {name!r} not found")


def _set_accessible_label(widget, label):
    """Best-effort screen-reader label for a widget (issue #8)."""
    try:
        widget.update_property([Gtk.AccessibleProperty.LABEL], [label])
    except Exception:
        pass


class PreviewWindow(Adw.Window):
    """The preview window: canvas + tools + per-exposure settings.

    Exposure dicts live on the canvas (see
    ``studio.ui.preview_canvas.PreviewCanvas.make_exposure``); this
    window owns their UI, the detection flow, the Test Scan and the
    "Scan Selected Exposures…" session. Scanner calls happen in
    background threads exactly like the Scan page's, so tests stub
    ``studio.acquire`` and never touch the real V550.
    """

    def __init__(self, settings=None, on_scan_completed=None, **kwargs):
        super().__init__(**kwargs)
        self.set_title(WINDOW_TITLE)
        self.set_default_size(WINDOW_WIDTH, WINDOW_HEIGHT)

        self._settings = settings
        self._on_scan_completed = on_scan_completed
        #: Optional callable -> True while the Scan page scans, so the
        #: single-scanner contract holds across both windows.
        self._busy_elsewhere = None
        #: Optional callable(title) raising a toast on the MAIN
        #: window's overlay (issue #56) — the preview window never
        #: grows a second ToastOverlay (issue #14 owns the one).
        self._toast_sink = None

        self._scan_config = {
            "resolution": 400,
            "source": "Flatbed",
            "film_type": None,
            "depth_id": "8",
            "output_path": "/tmp/densilume_scan.tiff",
            "batch_name": "",
        }

        self._preview_image = None   # PIL image for sampling + crops
        self._preview_path = None
        self._session_running = False
        self._test_running = False
        self._stop_requested = False
        self._loading = False        # suppress save-on-restore
        self._syncing_tools = False
        self._pulse_source = None
        self._picked = None          # last picked (r, g, b) sample
        self._default_wb_gains = None  # pipette default for new exposures
        self._test_window = None     # keep the Test Scan result alive
        # Batch counter fallback when no Settings is wired (issue #105).
        self._batch_counters = {}

        # Saved frame layouts (issue #102) — tests override this seam.
        self._layout_dir = layouts.default_layouts_dir()
        self._layout_dialog = None  # Save…/Rename… name dialog
        self._layout_name_entry = None
        self._layout_notes_entry = None

        self._offset_default = DEFAULT_OFFSET
        if self._settings is not None:
            try:
                self._offset_default = int(
                    self._settings.get("multiexposure_offset", DEFAULT_OFFSET)
                )
            except (TypeError, ValueError):
                self._offset_default = DEFAULT_OFFSET

        self._build_ui()

        # Escape stops a running session honestly (between items).
        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self._on_key_pressed)
        self.add_controller(keys)

        # Closing hides, never destroys: the window is created once by
        # the Scan page and reused (exposures survive).
        self.connect("close-request", self._on_close_request)

    # --- UI construction -------------------------------------------------

    def _build_ui(self):
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.set_content(outer)

        # The canvas is created first: the toolbar's tool toggles
        # reach it as soon as they are set up.
        self._canvas = PreviewCanvas()

        self._build_toolbar(outer)

        main = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        main.set_margin_top(8)
        main.set_margin_bottom(8)
        main.set_margin_start(12)
        main.set_margin_end(12)
        main.set_vexpand(True)
        outer.append(main)

        # LEFT: the canvas inside a ScrolledWindow — the preview is
        # contained and clipped to its container (issue #55's "the
        # preview free-floats over other widgets" complaint).
        self._scrolled = Gtk.ScrolledWindow()
        self._scrolled.set_policy(
            Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC
        )
        self._scrolled.set_hexpand(True)
        self._scrolled.set_vexpand(True)
        self._canvas.set_tooltip_text(
            "Draw tool: drag empty space to draw an exposure box; drag "
            "inside a box to move it; drag its corner handles to "
            "resize; double-click to zoom to it. Pan tool: drag to "
            "move the view. Pick tool: click to read a pixel's RGB and "
            "mm position. Scroll zooms at the cursor; Delete removes "
            "the selected exposure."
        )
        _set_accessible_label(self._canvas, "Preview image with exposure boxes")
        self._canvas.on_exposures_changed = self._on_canvas_exposures_changed
        self._canvas.on_selection_changed = self._on_canvas_selection_changed
        self._canvas.on_pick = self._on_pick
        self._canvas.on_motion = self._on_canvas_motion
        self._canvas.default_multipass = self._default_multipass()
        self._scrolled.set_child(self._canvas)
        main.append(self._scrolled)

        # The status bar is built before the sidebar: the exposure
        # rows update the count label as they are built.
        self._build_status_bar(outer)
        self._build_sidebar(main)

    def _build_toolbar(self, outer):
        toolbar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        toolbar.add_css_class("preview-toolbar")
        toolbar.set_margin_top(8)
        toolbar.set_margin_start(12)
        toolbar.set_margin_end(12)
        outer.append(toolbar)

        tool_label = Gtk.Label(label="Tool:")
        tool_label.add_css_class("dim-label")
        toolbar.append(tool_label)

        self._tool_buttons = {}
        for tool, label in (
            ("draw", "Draw"),
            ("pan", "Pan"),
            ("pick", "Pick Color"),
        ):
            button = Gtk.ToggleButton(label=label)
            button.add_css_class("tool-button")
            button.set_tooltip_text(
                {
                    "draw": "Draw, move and resize exposure boxes",
                    "pan": "Drag to pan the preview (no Ctrl needed)",
                    "pick": "Click to read RGB/mm and set white balance",
                }[tool]
            )
            _set_accessible_label(button, f"{label} tool")
            button.connect("toggled", self._make_tool_handler(tool))
            toolbar.append(button)
            self._tool_buttons[tool] = button
        self._tool_buttons["draw"].set_active(True)
        self._tool_buttons["draw"].add_css_class("active-tool")

        toolbar.append(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL))

        self._zoom_out_button = Gtk.Button.new_from_icon_name(
            "zoom-out-symbolic"
        )
        self._zoom_out_button.add_css_class("tool-button")
        self._zoom_out_button.set_tooltip_text("Zoom out")
        _set_accessible_label(self._zoom_out_button, "Zoom out")
        self._zoom_out_button.connect("clicked", lambda b: self._canvas.zoom_out())
        toolbar.append(self._zoom_out_button)

        self._zoom_in_button = Gtk.Button.new_from_icon_name("zoom-in-symbolic")
        self._zoom_in_button.add_css_class("tool-button")
        self._zoom_in_button.set_tooltip_text("Zoom in")
        _set_accessible_label(self._zoom_in_button, "Zoom in")
        self._zoom_in_button.connect("clicked", lambda b: self._canvas.zoom_in())
        toolbar.append(self._zoom_in_button)

        self._zoom_fit_button = Gtk.Button(label="Fit")
        self._zoom_fit_button.add_css_class("tool-button")
        self._zoom_fit_button.set_tooltip_text("Fit the whole preview in view")
        _set_accessible_label(self._zoom_fit_button, "Fit preview in view")
        self._zoom_fit_button.connect("clicked", lambda b: self._canvas.zoom_fit())
        toolbar.append(self._zoom_fit_button)

        self._zoom_100_button = Gtk.Button(label="100%")
        self._zoom_100_button.add_css_class("tool-button")
        self._zoom_100_button.set_tooltip_text("Show pixels at 1:1")
        _set_accessible_label(self._zoom_100_button, "Zoom to 100 percent")
        self._zoom_100_button.connect("clicked", lambda b: self._canvas.zoom_100())
        toolbar.append(self._zoom_100_button)

        toolbar.append(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL))

        self._detect_button = Gtk.Button(label="Detect Frames")
        self._detect_button.add_css_class("tool-button")
        self._detect_button.set_tooltip_text(
            "Find individual photos in the current preview at the "
            "chosen sensitivity (no new scan)"
        )
        _set_accessible_label(self._detect_button, "Detect frames")
        self._detect_button.connect("clicked", self._on_detect_frames)
        toolbar.append(self._detect_button)

        self._sensitivity_button = Gtk.MenuButton(label="Sensitivity: 50")
        self._sensitivity_button.set_tooltip_text(
            "Frame-detection sensitivity (0..100) — higher finds more, "
            "smaller boxes; lower is stricter"
        )
        _set_accessible_label(self._sensitivity_button, "Detection sensitivity")
        popover = Gtk.Popover()
        popover_box = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL, spacing=6
        )
        popover_box.set_margin_top(10)
        popover_box.set_margin_bottom(10)
        popover_box.set_margin_start(10)
        popover_box.set_margin_end(10)
        popover_label = Gtk.Label(label="Detection sensitivity")
        popover_label.add_css_class("heading")
        popover_box.append(popover_label)
        self._sensitivity_scale = Gtk.Scale.new_with_range(
            Gtk.Orientation.HORIZONTAL, 0, 100, 1
        )
        self._sensitivity_scale.set_draw_value(False)
        self._sensitivity_scale.set_size_request(220, -1)
        self._sensitivity_scale.set_value(50)
        self._sensitivity_scale.connect(
            "value-changed", self._on_sensitivity_changed
        )
        _set_accessible_label(self._sensitivity_scale, "Sensitivity value")
        popover_box.append(self._sensitivity_scale)
        popover.set_child(popover_box)
        self._sensitivity_button.set_popover(popover)
        toolbar.append(self._sensitivity_button)

        # --- saved frame layouts (issue #102) ---------------------------
        # Compact: the saved-layout dropdown plus Save…/Load/Rename…/
        # Delete. Layouts store the exposure-box GEOMETRY only.
        toolbar.append(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL))

        layouts_label = Gtk.Label(label="Layouts:")
        layouts_label.add_css_class("dim-label")
        toolbar.append(layouts_label)

        self._layout_entries = []
        self._layout_dropdown = Gtk.DropDown()
        self._layout_dropdown.set_size_request(150, -1)
        self._layout_dropdown.set_tooltip_text(
            "Saved exposure-box layouts — geometry only; per-exposure "
            "settings are not stored"
        )
        _set_accessible_label(self._layout_dropdown, "Saved layouts")
        toolbar.append(self._layout_dropdown)
        self._refresh_layouts_dropdown()

        self._layout_save_button = Gtk.Button(label="Save…")
        self._layout_save_button.add_css_class("tool-button")
        self._layout_save_button.set_tooltip_text(
            "Save the current exposure boxes as a named layout"
        )
        _set_accessible_label(self._layout_save_button, "Save layout")
        self._layout_save_button.connect("clicked", self._on_layout_save_clicked)
        toolbar.append(self._layout_save_button)

        self._layout_load_button = Gtk.Button(label="Load")
        self._layout_load_button.add_css_class("tool-button")
        self._layout_load_button.set_tooltip_text(
            "Replace the current exposure boxes with the chosen layout "
            "(per-exposure settings reset)"
        )
        _set_accessible_label(self._layout_load_button, "Load layout")
        self._layout_load_button.connect("clicked", self._on_layout_load_clicked)
        toolbar.append(self._layout_load_button)

        self._layout_rename_button = Gtk.Button(label="Rename…")
        self._layout_rename_button.add_css_class("tool-button")
        self._layout_rename_button.set_tooltip_text(
            "Rename the chosen layout"
        )
        _set_accessible_label(self._layout_rename_button, "Rename layout")
        self._layout_rename_button.connect(
            "clicked", self._on_layout_rename_clicked
        )
        toolbar.append(self._layout_rename_button)

        self._layout_delete_button = Gtk.Button(label="Delete")
        self._layout_delete_button.add_css_class("tool-button")
        self._layout_delete_button.set_tooltip_text(
            "Delete the chosen layout (the scans themselves are never "
            "touched)"
        )
        _set_accessible_label(self._layout_delete_button, "Delete layout")
        self._layout_delete_button.connect(
            "clicked", self._on_layout_delete_clicked
        )
        toolbar.append(self._layout_delete_button)

    def _build_sidebar(self, main):
        sidebar_scroll = Gtk.ScrolledWindow()
        sidebar_scroll.set_policy(
            Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC
        )
        sidebar_scroll.set_size_request(SIDEBAR_WIDTH, -1)
        sidebar = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        sidebar.add_css_class("preview-sidebar")
        sidebar_scroll.set_child(sidebar)
        main.append(sidebar_scroll)

        # --- exposure list ------------------------------------------------
        self._exposures_group = Adw.PreferencesGroup(
            title="Exposures",
            description=(
                "Tick the exposures to scan — each scans to its own "
                "file. Click a row to select it for per-exposure "
                "settings."
            ),
        )
        sidebar.append(self._exposures_group)
        self._exposure_rows = []  # [{"row", "check", "remove"}]
        self._rebuild_exposure_rows()

        self._add_button = Gtk.Button(label="+ Add Exposure")
        self._add_button.set_tooltip_text(
            "Add a 36 × 24 mm exposure box centered in the current view"
        )
        _set_accessible_label(self._add_button, "Add exposure")
        self._add_button.connect("clicked", self._on_add_exposure)
        sidebar.append(self._add_button)

        # --- per-exposure settings (ALWAYS visible — issue #55) ----------
        self._settings_group = Adw.PreferencesGroup(title="Exposure Settings")
        self._settings_group.set_description(
            "Select an exposure (or add one) to adjust its settings."
        )
        sidebar.append(self._settings_group)

        self._brightness_row = Adw.SpinRow(title="Brightness")
        self._brightness_row.set_adjustment(
            Gtk.Adjustment(
                value=0, lower=-100, upper=100,
                step_increment=1, page_increment=10, page_size=0,
            )
        )
        self._brightness_row.set_tooltip_text(
            "Brightness shift for this exposure, -100 to 100"
        )
        _set_accessible_label(self._brightness_row, "Exposure brightness")
        self._brightness_row.connect(
            "notify::value", self._on_brightness_changed
        )
        self._settings_group.add(self._brightness_row)

        self._contrast_row = Adw.SpinRow(title="Contrast")
        self._contrast_row.set_adjustment(
            Gtk.Adjustment(
                value=0, lower=-100, upper=100,
                step_increment=1, page_increment=10, page_size=0,
            )
        )
        self._contrast_row.set_tooltip_text(
            "Contrast shift for this exposure, -100 to 100"
        )
        _set_accessible_label(self._contrast_row, "Exposure contrast")
        self._contrast_row.connect("notify::value", self._on_contrast_changed)
        self._settings_group.add(self._contrast_row)

        self._multi_switch = Adw.SwitchRow(
            title="Multi-pass capture (auto-align and merge)",
        )
        self._multi_switch.set_subtitle(
            "Scans a second pass at a shifted brightness, automatically "
            "aligns it with the first, and merges the two into ONE file. "
            "Capture stays 8-bit; the align and merge are software."
        )
        _set_accessible_label(
            self._multi_switch, "Multi-pass capture, auto-align and merge"
        )
        self._multi_switch.connect("notify::active", self._on_multi_toggled)
        self._settings_group.add(self._multi_switch)

        self._offset_row = Adw.SpinRow(title="Extra-pass brightness offset")
        self._offset_row.set_adjustment(
            Gtk.Adjustment(
                value=self._offset_default, lower=-100, upper=100,
                step_increment=5, page_increment=25, page_size=0,
            )
        )
        self._offset_row.set_tooltip_text(
            "Extra-pass brightness offset, -100 to 100"
        )
        _set_accessible_label(
            self._offset_row, "Extra-pass brightness offset"
        )
        self._offset_row.connect("notify::value", self._on_offset_changed)
        self._settings_group.add(self._offset_row)

        # Noise reduction by averaging N passes (issue #106). Honest
        # label: what it does, the √N law, and the N-passes cost.
        self._multisample_row = Adw.ComboRow(title=MULTISAMPLE_TITLE)
        multisample_model = Gtk.StringList()
        for label in MULTISAMPLE_LABELS:
            multisample_model.append(label)
        self._multisample_row.set_model(multisample_model)
        self._multisample_row.set_selected(0)
        self._multisample_row.set_tooltip_text(MULTISAMPLE_TOOLTIP)
        _set_accessible_label(self._multisample_row, MULTISAMPLE_TITLE)
        self._multisample_row.connect(
            "notify::selected", self._on_multisample_changed
        )
        self._settings_group.add(self._multisample_row)

        # Histogram + levels (markers are the levels sliders).
        levels_box = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL, spacing=6
        )
        levels_box.add_css_class("card")
        levels_box.add_css_class("levels-card")
        levels_box.set_margin_top(6)
        levels_box.set_margin_bottom(6)
        levels_box.set_margin_start(2)
        levels_box.set_margin_end(2)
        levels_label = Gtk.Label(
            label="Levels — drag the black / mid / white markers"
        )
        levels_label.set_halign(Gtk.Align.START)
        levels_label.add_css_class("dim-label")
        levels_box.append(levels_label)
        self._histogram = HistogramWidget()
        self._histogram.set_hexpand(True)
        self._histogram.set_tooltip_text(
            "R/G/B histogram of this exposure's preview crop; drag the "
            "markers to set the black point, mid gamma and white point"
        )
        _set_accessible_label(self._histogram, "Histogram with level markers")
        self._histogram.on_levels_changed = self._on_levels_changed
        levels_box.append(self._histogram)
        self._settings_group.add(levels_box)

        self._profile_row = Adw.ActionRow(
            title="Film profile",
            subtitle="Inspired by stock characteristics — not manufacturer data",
        )
        profile_names = ["None"] + [
            profile["name"] for profile in filmprofiles.list_profiles()
        ]
        self._profile_ids = [None] + [
            profile["id"] for profile in filmprofiles.list_profiles()
        ]
        self._profile_dropdown = Gtk.DropDown.new_from_strings(profile_names)
        self._profile_dropdown.set_valign(Gtk.Align.CENTER)
        self._profile_dropdown.set_tooltip_text(
            "Film-stock-inspired profile applied at scan time"
        )
        _set_accessible_label(self._profile_dropdown, "Film profile")
        self._profile_dropdown.connect(
            "notify::selected", self._on_profile_changed
        )
        self._profile_row.add_suffix(self._profile_dropdown)
        self._settings_group.add(self._profile_row)

        self._sharpen_row = Adw.SpinRow(title="Sharpen")
        self._sharpen_row.set_adjustment(
            Gtk.Adjustment(
                value=0, lower=0, upper=10,
                step_increment=0.5, page_increment=2, page_size=0,
            )
        )
        self._sharpen_row.set_digits(1)
        self._sharpen_row.set_subtitle("Unsharp-mask amount (0 = off)")
        self._sharpen_row.set_tooltip_text("Sharpening amount, 0 to 10")
        _set_accessible_label(self._sharpen_row, "Sharpen amount")
        self._sharpen_row.connect("notify::value", self._on_sharpen_changed)
        self._settings_group.add(self._sharpen_row)

        self._grain_row = Adw.SpinRow(title="Grain reduction")
        self._grain_row.set_adjustment(
            Gtk.Adjustment(
                value=0, lower=0, upper=7,
                step_increment=1, page_increment=2, page_size=0,
            )
        )
        self._grain_row.set_subtitle("Median-filter strength (0 = off)")
        self._grain_row.set_tooltip_text("Grain reduction strength, 0 to 7")
        _set_accessible_label(self._grain_row, "Grain reduction strength")
        self._grain_row.connect("notify::value", self._on_grain_changed)
        self._settings_group.add(self._grain_row)

        self._heal_switch = Adw.SwitchRow(title="Smart Heal")
        self._heal_switch.set_subtitle(
            "Software dust &amp; scratch detection + repair. There is NO "
            "infrared channel on the V550 — this works on pixels only."
        )
        self._heal_switch.set_tooltip_text(
            "Software defect detection + repair for this exposure"
        )
        _set_accessible_label(self._heal_switch, "Smart Heal")
        self._heal_switch.connect("notify::active", self._on_heal_toggled)
        self._settings_group.add(self._heal_switch)

        self._heal_sensitivity_row = Adw.SpinRow(title="Heal sensitivity")
        self._heal_sensitivity_row.set_adjustment(
            Gtk.Adjustment(
                value=50, lower=0, upper=100,
                step_increment=5, page_increment=25, page_size=0,
            )
        )
        self._heal_sensitivity_row.set_tooltip_text(
            "Defect-detection sensitivity, 0 to 100"
        )
        _set_accessible_label(self._heal_sensitivity_row, "Heal sensitivity")
        self._heal_sensitivity_row.connect(
            "notify::value", self._on_heal_sensitivity_changed
        )
        self._settings_group.add(self._heal_sensitivity_row)

        self._wb_row = Adw.ActionRow(title="White balance")
        self._wb_row.set_subtitle("None — use the Pick Color tool")
        self._wb_row.set_tooltip_text(
            "Gains set by the Pick Color tool's \"Use as white balance\""
        )
        self._wb_reset_button = Gtk.Button(label="Reset")
        self._wb_reset_button.set_valign(Gtk.Align.CENTER)
        self._wb_reset_button.set_tooltip_text(
            "Remove this exposure's white-balance gains"
        )
        _set_accessible_label(self._wb_reset_button, "Reset white balance")
        self._wb_reset_button.connect("clicked", self._on_wb_reset)
        self._wb_row.add_suffix(self._wb_reset_button)
        self._settings_group.add(self._wb_row)

        # --- saved settings (issue #74) ---------------------------------
        self._recipe_row = Adw.ActionRow(title="Saved settings")
        self._recipe_row.set_subtitle("Scan this exposure to save its settings")
        self._save_recipe_button = Gtk.Button(label="Save Settings to Capture")
        self._save_recipe_button.set_valign(Gtk.Align.CENTER)
        self._save_recipe_button.set_tooltip_text(
            "Write this exposure's settings to a .densilume.json file beside "
            "its last capture (the capture itself is never modified)"
        )
        _set_accessible_label(self._save_recipe_button, "Save settings to capture")
        self._save_recipe_button.connect("clicked", self._on_save_recipe)
        self._recipe_row.add_suffix(self._save_recipe_button)
        self._load_recipe_button = Gtk.Button(label="Load Settings from Capture…")
        self._load_recipe_button.set_valign(Gtk.Align.CENTER)
        self._load_recipe_button.set_tooltip_text(
            "Apply the settings saved beside an earlier capture to this exposure"
        )
        _set_accessible_label(self._load_recipe_button, "Load settings from capture")
        self._load_recipe_button.connect("clicked", self._on_load_recipe_clicked)
        self._recipe_row.add_suffix(self._load_recipe_button)
        self._settings_group.add(self._recipe_row)

        # --- scan once, split (issue #107) -------------------------------
        # The scanner-capture controls swap their tooltips and grey out
        # while the option is on (one capture cannot carry per-exposure
        # brightness/contrast; multi-pass and multi-sampling need
        # several captures).
        self._capture_control_tooltips = {
            self._brightness_row: (
                self._brightness_row.get_tooltip_text(),
                SPLIT_CAPTURE_TOOLTIP,
            ),
            self._contrast_row: (
                self._contrast_row.get_tooltip_text(),
                SPLIT_CAPTURE_TOOLTIP,
            ),
            self._multisample_row: (
                self._multisample_row.get_tooltip_text(),
                SPLIT_MULTISAMPLE_TOOLTIP,
            ),
        }
        # The multi-pass controls (switch + extra-pass offset) answer to
        # TWO greying conditions — split mode and multi-sampling
        # superseding them (issues #107/#106) — so they are composed in
        # _update_multipass_controls instead of the loop above.
        self._multi_switch_original_tooltip = self._multi_switch.get_tooltip_text()
        self._offset_row_original_tooltip = self._offset_row.get_tooltip_text()
        self._split_check = Gtk.CheckButton(label=SPLIT_SCAN_LABEL)
        self._split_check.set_tooltip_text(SPLIT_SCAN_TOOLTIP)
        _set_accessible_label(self._split_check, SPLIT_SCAN_LABEL)
        self._split_check.connect("toggled", self._on_split_toggled)
        sidebar.append(self._split_check)

        # --- action buttons ----------------------------------------------
        actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        sidebar.append(actions)

        self._test_scan_button = Gtk.Button(label="Test Scan")
        self._test_scan_button.set_tooltip_text(
            "Scan ONLY the selected exposure's box at its current "
            "settings and show the result (originals are never modified)"
        )
        _set_accessible_label(self._test_scan_button, "Test scan")
        self._test_scan_button.connect("clicked", self._on_test_scan)
        actions.append(self._test_scan_button)

        self._scan_exposures_button = Gtk.Button(
            label="Scan Selected Exposures…"
        )
        self._scan_exposures_button.add_css_class("suggested-action")
        self._scan_exposures_button.set_tooltip_text(
            "Scan every ticked exposure to its own file"
        )
        _set_accessible_label(
            self._scan_exposures_button, "Scan selected exposures"
        )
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

        # --- Scan & Archive (issue #105) --------------------------------
        archive_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        sidebar.append(archive_box)

        engine_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        engine_label = Gtk.Label(label="Convert with:")
        engine_label.add_css_class("dim-label")
        engine_box.append(engine_label)

        engine_names = ["None"]
        self._engine_adapters = []
        try:
            for adapter in get_all_adapters():
                self._engine_adapters.append(adapter)
                engine_names.append(adapter.name)
        except Exception:
            # Discovery must never keep the window from opening.
            self._engine_adapters = []
            engine_names = ["None"]
        self._engine_dropdown = Gtk.DropDown.new_from_strings(engine_names)
        self._engine_dropdown.set_hexpand(True)
        self._engine_dropdown.set_tooltip_text(
            "Engine for Scan & Archive: \"None\" archives the scans as "
            "captured; a chosen converter runs on each finished scan "
            "(results in converted/) and its positive is archived "
            "alongside the scan"
        )
        _set_accessible_label(
            self._engine_dropdown, "Convert engine for Scan and Archive"
        )
        engine_box.append(self._engine_dropdown)
        archive_box.append(engine_box)

        self._scan_archive_button = Gtk.Button(label="Scan & Archive")
        self._scan_archive_button.set_tooltip_text(
            "Scan every ticked exposure to its own file, optionally "
            "convert each finished scan with the chosen engine, and "
            "archive the results into archive/ (originals are never "
            "modified)"
        )
        _set_accessible_label(self._scan_archive_button, "Scan and archive")
        self._scan_archive_button.connect("clicked", self._on_scan_archive)
        archive_box.append(self._scan_archive_button)

    def _build_status_bar(self, outer):
        bottom = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        bottom.add_css_class("status-bar")
        bottom.set_margin_top(6)
        bottom.set_margin_bottom(8)
        bottom.set_margin_start(12)
        bottom.set_margin_end(12)
        outer.append(bottom)

        self._readout_label = Gtk.Label(label="—")
        self._readout_label.set_halign(Gtk.Align.START)
        self._readout_label.add_css_class("dim-label")
        self._readout_label.set_tooltip_text(
            "RGB and mm position under the cursor"
        )
        bottom.append(self._readout_label)

        self._use_wb_button = Gtk.Button(label="Use as white balance")
        self._use_wb_button.set_sensitive(False)
        self._use_wb_button.set_tooltip_text(
            "Compute white-balance gains from the last picked pixel"
        )
        _set_accessible_label(self._use_wb_button, "Use picked pixel as white balance")
        self._use_wb_button.connect("clicked", self._on_use_wb)
        bottom.append(self._use_wb_button)

        self._status_label = Gtk.Label()
        self._status_label.set_halign(Gtk.Align.START)
        self._status_label.set_hexpand(True)
        self._status_label.set_ellipsize(Pango.EllipsizeMode.END)
        self._status_label.set_tooltip_text("Preview window status")
        bottom.append(self._status_label)

        self._count_label = Gtk.Label(label="0 exposures")
        self._count_label.set_halign(Gtk.Align.END)
        self._count_label.add_css_class("dim-label")
        self._count_label.set_tooltip_text(
            "Number of exposures in the list"
        )
        bottom.append(self._count_label)

        self._progress_bar = Gtk.ProgressBar()
        self._progress_bar.set_visible(False)
        outer.append(self._progress_bar)

    # --- config / lifecycle ---------------------------------------------

    def set_scan_config(self, config):
        """Install the Scan page's current settings (issue #55).

        Keys: ``resolution``, ``source``, ``film_type``, ``depth_id``,
        ``output_path`` and ``batch_name`` (issue #105) — everything
        Test Scan and the per-exposure session need besides the
        exposure's own settings.
        """
        if config:
            self._scan_config.update(config)

    def set_busy_provider(self, provider):
        """Callable -> True while something ELSE holds the scanner."""
        self._busy_elsewhere = provider

    def set_toast_sink(self, sink):
        """Callable(title) that raises toasts on the main window (issue #56)."""
        self._toast_sink = sink

    def _toast(self, title):
        """Raise a toast through the sink; silent without one (tests)."""
        if self._toast_sink is not None:
            self._toast_sink(title)

    def is_busy(self):
        """True while this window runs a scan (Test Scan or session)."""
        if self._session_running or self._test_running:
            return True
        provider = self._busy_elsewhere
        return bool(provider()) if provider is not None else False

    def _on_close_request(self, window):
        self.hide()
        return True

    def _make_tool_handler(self, tool):
        def handler(button):
            if self._syncing_tools:
                return
            if button.get_active():
                self._canvas.set_tool(tool)
                self._syncing_tools = True
                try:
                    for name, other in self._tool_buttons.items():
                        other.set_active(name == tool)
                        if name == tool:
                            other.add_css_class("active-tool")
                        else:
                            other.remove_css_class("active-tool")
                finally:
                    self._syncing_tools = False
            else:
                # Never leave every tool off — keep this one on.
                self._syncing_tools = True
                try:
                    button.set_active(True)
                    button.add_css_class("active-tool")
                finally:
                    self._syncing_tools = False

        return handler

    # --- preview landing + detection ------------------------------------

    def show_preview(self, result):
        """Install a finished preview scan and run detection.

        ``result`` is ``acquire.preview_scan``'s dict: the delivered
        pixel size, the COMPUTED per-axis dpi (never the TIFF tag) and
        the output path of the disposable preview TIFF.
        """
        width = int(result.get("width") or 0)
        height = int(result.get("height") or 0)
        dpi = result.get("dpi") or (400.0, 400.0)
        output_path = str(result.get("output_path") or "")
        if width <= 0 or height <= 0 or not output_path:
            self.set_status("the preview scan reported no usable image")
            return
        try:
            with Image.open(output_path) as im:
                self._preview_image = im.convert("RGB")
            pixbuf = GdkPixbuf.Pixbuf.new_from_file(output_path)
            texture = Gdk.Texture.new_for_pixbuf(pixbuf)
        except Exception as exc:
            self._preview_image = None
            self.set_status(f"the preview image could not be loaded: {exc}")
            return

        self._preview_path = Path(output_path)
        self._canvas.set_preview(
            texture, (width, height), (float(dpi[0]), float(dpi[1]))
        )
        self._run_detection()

    def _on_detect_frames(self, button):
        """Re-run detection on the current preview (no new scan)."""
        if self._preview_path is None:
            self.set_status(
                "No preview yet — press Preview on the Scan page first."
            )
            return
        self._run_detection()

    def _on_sensitivity_changed(self, scale):
        value = int(scale.get_value())
        self._sensitivity_button.set_label(f"Sensitivity: {value}")

    def _run_detection(self):
        """Detection is a helper: results become editable exposures.

        ``framedetect`` v2 (issue #53) receives the computed per-axis
        dpi and the sensitivity scale's value, so gaps and minimum
        sizes are physical (mm) and the owner can tune the result.
        """
        if self._preview_path is None:
            self.set_status(
                "No preview yet — press Preview on the Scan page first."
            )
            return
        options = {
            "dpi": tuple(self._canvas.get_dpi()),
            "sensitivity": int(self._sensitivity_scale.get_value()),
        }
        detection = framedetect.detect_frames(str(self._preview_path), options)
        frames = detection.get("frames") or []
        if frames:
            exposures = [
                self._canvas.make_exposure(
                    (box["x0"], box["y0"], box["x1"], box["y1"]),
                    self._canvas.default_multipass,
                )
                for box in frames
            ]
            self._canvas.set_exposures(exposures)
            self.set_status(
                f"{len(self._canvas.exposures)} exposures detected — "
                f"refine the boxes or draw your own"
            )
        else:
            note = (
                detection.get("note")
                or detection.get("error")
                or "no inter-frame gaps found"
            )
            self._canvas.set_exposures([])
            self.set_status(
                f"No exposures detected ({note}) — adjust the strip "
                f"placement so gaps between frames are visible, raise "
                f"the sensitivity, or draw boxes by hand"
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

    # --- saved frame layouts (issue #102 / PAR-52) ----------------------

    def _refresh_layouts_dropdown(self):
        """Reload the layouts into the dropdown (issue #102).

        User layouts come first (``layouts.list_layouts``), then the
        built-in starter layouts (``layouts.built_in_layouts``) in
        order, each displayed with a `` (built-in)`` suffix. The
        previous selection is kept when its entry is still present.
        """
        previous = self._selected_layout()
        user_names = layouts.list_layouts(self._layout_dir)
        self._layout_entries = [("user", name) for name in user_names]
        self._layout_entries += [
            ("built-in", entry["name"]) for entry in layouts.built_in_layouts()
        ]
        model = Gtk.StringList()
        for kind, name in self._layout_entries:
            model.append(
                f"{name}{BUILT_IN_SUFFIX}" if kind == "built-in" else name
            )
        self._layout_dropdown.set_model(model)
        if self._layout_entries:
            try:
                index = self._layout_entries.index(previous)
            except ValueError:
                index = 0
            self._layout_dropdown.set_selected(index)
        else:
            self._layout_dropdown.set_selected(Gtk.INVALID_LIST_POSITION)

    def _selected_layout(self):
        """``(kind, name)`` of the chosen layout, or None (issue #102).

        ``kind`` is ``"user"`` (a layout file on disk) or ``"built-in"``
        (one of ``layouts.built_in_layouts``); ``name`` is the layout's
        own display name, without the dropdown's suffix.
        """
        index = self._layout_dropdown.get_selected()
        if 0 <= index < len(self._layout_entries):
            return self._layout_entries[index]
        return None

    def _on_layout_save_clicked(self, button):
        """"Save…": save the current exposure boxes as a named layout."""
        if not self._canvas.exposures:
            self.set_status(
                "Nothing to save — draw or detect exposure boxes first."
            )
            return
        self._open_layout_dialog("save").present()

    def _on_layout_load_clicked(self, button):
        """"Load": replace the exposure boxes with the chosen layout."""
        self._load_selected_layout()

    def _on_layout_rename_clicked(self, button):
        """"Rename…": ask for a new name for the chosen layout."""
        selected = self._selected_layout()
        if selected is None:
            self.set_status("Select a layout to rename first.")
            return
        if selected[0] == "built-in":
            self.set_status(BUILT_IN_PROTECTED_STATUS)
            return
        self._open_layout_dialog("rename", initial=selected[1]).present()

    def _on_layout_delete_clicked(self, button):
        """"Delete": remove the chosen layout (no confirmation needed)."""
        self._delete_selected_layout()

    def _open_layout_dialog(self, mode, initial=""):
        """Build the name (+ notes) dialog for Save…/Rename… (issue #102).

        ``mode`` is ``"save"`` or ``"rename"``. Returns the built
        (not yet presented) dialog; the click handlers present it. The
        dialog routes its answer through ``_on_layout_dialog_response``
        to the plain action methods, so the wiring stays
        headless-testable.
        """
        if mode == "save":
            heading = "Save Layout"
            body = (
                "Save the current exposure boxes as a named layout. "
                "Layouts store geometry only — per-exposure settings "
                "are not stored."
            )
            accept_id, accept_label = "save", "Save"
        else:
            heading = "Rename Layout"
            body = "Choose a new name for this layout."
            accept_id, accept_label = "rename", "Rename"
        dialog = Adw.MessageDialog(heading=heading, body=body)
        dialog.set_transient_for(self)
        dialog.set_modal(True)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        name_entry = Gtk.Entry()
        name_entry.set_text(initial)
        name_entry.set_placeholder_text("Layout name")
        _set_accessible_label(name_entry, "Layout name")
        box.append(name_entry)
        notes_entry = None
        if mode == "save":
            notes_entry = Gtk.Entry()
            notes_entry.set_placeholder_text("Notes (optional)")
            _set_accessible_label(notes_entry, "Layout notes")
            box.append(notes_entry)
        dialog.set_extra_child(box)
        dialog.add_response("cancel", "Cancel")
        dialog.add_response(accept_id, accept_label)
        dialog.set_response_appearance(
            accept_id, Adw.ResponseAppearance.SUGGESTED
        )
        dialog.set_default_response(accept_id)
        self._layout_dialog = dialog
        self._layout_name_entry = name_entry
        self._layout_notes_entry = notes_entry
        dialog.connect("response", self._on_layout_dialog_response)
        return dialog

    def _on_layout_dialog_response(self, dialog, response):
        """Route the Save/Rename dialog's answer to the action."""
        try:
            if response == "save":
                notes = self._layout_notes_entry
                self._save_layout_as(
                    self._layout_name_entry.get_text(),
                    notes.get_text() if notes is not None else "",
                )
            elif response == "rename":
                self._rename_layout_to(self._layout_name_entry.get_text())
        finally:
            dialog.destroy()

    def _save_layout_as(self, name, notes=""):
        """Save every exposure's mm box as the named layout (issue #102).

        Geometry only — the layout records ``[left, top, width,
        height]`` mm per exposure and the scan source it was saved
        under. Every ``ValueError`` from ``studio.layouts`` is
        surfaced in the status line; the app never crashes on a bad
        name.
        """
        frames = [tuple(exposure["mm"]) for exposure in self._canvas.exposures]
        try:
            layouts.save_layout(
                self._layout_dir,
                name,
                self._scan_config["source"],
                frames,
                notes,
            )
        except ValueError as exc:
            self.set_status(f"Could not save the layout: {exc}")
            return
        self._refresh_layouts_dropdown()
        self.set_status(
            f'Layout "{str(name).strip()}" saved ({len(frames)} exposure boxes).'
        )

    def _load_selected_layout(self):
        """Load the chosen layout's frames as fresh exposures.

        Works for user and built-in layouts alike (issue #102).
        Requires a live preview (layouts are placed in preview
        millimetres). Each frame is clamped to the source's scan area,
        mapped mm -> preview px at the computed per-axis DPI and made
        a fresh exposure — per-exposure settings reset to defaults by
        design (layouts persist GEOMETRY only).
        """
        selected = self._selected_layout()
        if selected is None:
            self.set_status("Select a layout to load first.")
            return
        if (
            self._canvas.get_preview_px_size() is None
            or self._canvas.get_dpi()[0] <= 0
        ):
            self.set_status(
                "Load a preview first — layouts are placed in preview "
                "millimetres."
            )
            return
        kind, name = selected
        try:
            if kind == "built-in":
                layout = _built_in_layout(name)
            else:
                layout = layouts.load_layout(self._layout_dir, name)
        except ValueError as exc:
            self.set_status(f"Could not load the layout: {exc}")
            return
        bounds = _source_bounds(self._scan_config["source"])
        clamped = layouts.clamp_frames(layout["frames"], bounds)
        changed = sum(
            1
            for original, box in zip(layout["frames"], clamped)
            if original != box
        )
        dpi_x, dpi_y = self._canvas.get_dpi()

        def px_box(left, top, width, height):
            """mm -> preview px: the exact inverse of px_to_mm_v2."""
            return (
                left * dpi_x / MM_PER_INCH,
                top * dpi_y / MM_PER_INCH,
                (left + width) * dpi_x / MM_PER_INCH,
                (top + height) * dpi_y / MM_PER_INCH,
            )

        exposures = [
            self._canvas.make_exposure(px_box(*box)) for box in clamped
        ]
        self._canvas.set_exposures(exposures)
        status = (
            f'Layout "{layout["name"]}" loaded — {len(exposures)} exposure '
            "boxes"
        )
        if changed:
            status += f" ({changed} boxes clamped to the scan area"
            status += "; per-exposure settings reset)"
        else:
            status += " (per-exposure settings reset)"
        self.set_status(status + ".")

    def _rename_layout_to(self, new_name):
        """Rename the chosen layout to ``new_name`` (issue #102)."""
        old = self._selected_layout()
        if old is None:
            self.set_status("Select a layout to rename first.")
            return
        if old[0] == "built-in":
            self.set_status(BUILT_IN_PROTECTED_STATUS)
            return
        try:
            layouts.rename_layout(self._layout_dir, old[1], new_name)
        except ValueError as exc:
            self.set_status(f"Could not rename the layout: {exc}")
            return
        self._refresh_layouts_dropdown()
        self.set_status(
            f'Layout "{old[1]}" renamed to "{str(new_name).strip()}".'
        )

    def _delete_selected_layout(self):
        """Delete the chosen layout — never the scans themselves."""
        selected = self._selected_layout()
        if selected is None:
            self.set_status("Select a layout to delete first.")
            return
        if selected[0] == "built-in":
            self.set_status(BUILT_IN_PROTECTED_STATUS)
            return
        name = selected[1]
        try:
            removed = layouts.delete_layout(self._layout_dir, name)
        except ValueError as exc:
            self.set_status(f"Could not delete the layout: {exc}")
            return
        self._refresh_layouts_dropdown()
        if removed:
            self.set_status(f'Layout "{name}" deleted.')
        else:
            self.set_status(
                f'Layout "{name}" was already gone — nothing deleted.'
            )

    # --- exposure list ---------------------------------------------------

    def _on_canvas_exposures_changed(self):
        """Canvas state -> rows + labels (the count == list length)."""
        exposures = self._canvas.exposures
        if len(self._exposure_rows) != len(exposures):
            self._rebuild_exposure_rows()
        else:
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
        self._update_count_label()
        self._update_exposure_settings()

    def _on_canvas_selection_changed(self):
        self._sync_selection_rows()
        self._update_exposure_settings()

    def _rebuild_exposure_rows(self):
        for entry in self._exposure_rows:
            self._exposures_group.remove(entry["row"])
        self._exposure_rows = []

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
            self._exposure_rows.append(
                {"row": row, "check": check, "remove": remove}
            )

        self._sync_selection_rows()
        self._update_count_label()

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
        selected = self._canvas.get_selected_index()
        for index, entry in enumerate(self._exposure_rows):
            if index == selected:
                entry["row"].add_css_class("selected")
            else:
                entry["row"].remove_css_class("selected")

    def _update_count_label(self):
        """The ONE count: ALWAYS the exposure list's length (issue #55's
        "2 exposures detected" vs 3 rows bug)."""
        count = len(self._canvas.exposures)
        self._count_label.set_text(
            f"{count} exposure" + ("s" if count != 1 else "")
        )

    def _on_add_exposure(self, button):
        """"+ Add Exposure": a 36x24 mm box centered in the current view."""
        dpi_x, dpi_y = self._canvas.get_dpi()
        width_px = NEW_EXPOSURE_MM[0] * dpi_x / MM_PER_INCH
        height_px = NEW_EXPOSURE_MM[1] * dpi_y / MM_PER_INCH
        center_x, center_y = self._canvas.view_center_preview()
        self._canvas.add_exposure_px(
            (
                center_x - width_px / 2.0,
                center_y - height_px / 2.0,
                center_x + width_px / 2.0,
                center_y + height_px / 2.0,
            )
        )

    # --- per-exposure settings ------------------------------------------

    def _selected_exposure(self):
        return self._canvas.selected_exposure()

    def _update_exposure_settings(self):
        """Refresh the ALWAYS-visible settings group for the selection.

        Values live in the exposure dict (runtime state — per-exposure
        values are NEVER persisted); controls update the dict
        immediately. With no selection the group stays visible but
        insensitive and says so — settings are never hidden again
        (issue #55's "per-exposure settings invisible" complaint).
        """
        exposure = self._selected_exposure()
        self._settings_group.set_sensitive(exposure is not None)
        if exposure is None:
            self._settings_group.set_description(
                "Select an exposure (or add one) to adjust its settings."
            )
            self._histogram.set_source(None)
            self._histogram.set_levels(*NO_LEVELS)
            self._update_wb_row(None)
            self._save_recipe_button.set_sensitive(False)
            return

        index = self._canvas.get_selected_index()
        self._settings_group.set_description(
            f"Editing Exposure {index + 1} — adjustments are written to "
            f"NEW files at scan time; originals are never modified."
        )
        self._loading = True
        try:
            self._brightness_row.set_value(int(exposure.get("brightness") or 0))
            self._contrast_row.set_value(int(exposure.get("contrast") or 0))
            multisample = exposure.get("multisample")
            self._multisample_row.set_selected(
                MULTISAMPLE_VALUES.index(multisample)
                if multisample in MULTISAMPLE_VALUES
                else 0
            )
            multipass = exposure.get("multipass")
            self._multi_switch.set_active(multipass is not None)
            self._offset_row.set_value(
                int(multipass) if multipass is not None else self._offset_default
            )
            black, mid, white = tuple(exposure.get("levels") or NO_LEVELS)
            self._histogram.set_levels(black, mid, white)
            profile = exposure.get("profile")
            self._profile_dropdown.set_selected(
                self._profile_ids.index(profile) if profile in self._profile_ids else 0
            )
            self._sharpen_row.set_value(float(exposure.get("sharpen") or 0.0))
            self._grain_row.set_value(int(exposure.get("grain") or 0))
            self._heal_switch.set_active(bool(exposure.get("heal")))
            self._heal_sensitivity_row.set_value(
                int(exposure.get("heal_sensitivity", 50))
            )
        finally:
            self._loading = False
        self._update_multipass_controls()
        self._heal_sensitivity_row.set_sensitive(bool(exposure.get("heal")))
        self._refresh_histogram(exposure)
        self._update_wb_row(exposure)
        capture = exposure.get("capture_path")
        self._save_recipe_button.set_sensitive(bool(capture))
        self._recipe_row.set_subtitle(
            f"Last capture: {Path(capture).name}"
            if capture
            else "Scan this exposure to save its settings"
        )

    def _refresh_histogram(self, exposure):
        """Feed the histogram the preview crop of the exposure's box."""
        crop = None
        px = exposure.get("px")
        if self._preview_image is not None and px is not None:
            x0, y0, x1, y1 = (int(v) for v in px)
            if x1 > x0 and y1 > y0:
                crop = self._preview_image.crop((x0, y0, x1, y1))
        self._histogram.set_source(crop)

    def _on_brightness_changed(self, row, param):
        if self._loading:
            return
        exposure = self._selected_exposure()
        if exposure is not None:
            exposure["brightness"] = int(row.get_value())

    def _on_contrast_changed(self, row, param):
        if self._loading:
            return
        exposure = self._selected_exposure()
        if exposure is not None:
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
        self._update_multipass_controls()

    def _on_multisample_changed(self, row, param):
        """Store the per-exposure multi-sampling choice (issue #106).

        ``Off``/``2 passes``/``4 passes``/``8 passes`` map to
        ``None``/``2``/``4``/``8`` on the exposure dict. Setting a pass
        count supersedes multi-pass (the worker hard-ignores stale
        multipass values) and greys the multi-pass controls out.
        """
        if self._loading:
            return
        exposure = self._selected_exposure()
        if exposure is None:
            return
        index = int(row.get_selected())
        exposure["multisample"] = (
            MULTISAMPLE_VALUES[index]
            if 0 <= index < len(MULTISAMPLE_VALUES)
            else None
        )
        self._update_multipass_controls()

    def _update_multipass_controls(self):
        """Multi-pass controls answer to TWO greying conditions.

        They grey out in split mode (issue #107 — multi-pass needs
        several captures) AND while the exposure multi-samples (issue
        #106 — multi-sampling supersedes multi-pass); the tooltips say
        which applies. The extra-pass offset additionally stays grey
        until multi-pass is actually switched on.
        """
        exposure = self._selected_exposure()
        multisample = (exposure or {}).get("multisample")
        split = self._split_check.get_active()
        superseded = multisample is not None
        if split:
            note = SPLIT_MULTIPASS_TOOLTIP
        elif superseded:
            note = MULTIPASS_SUPERSEDED_TOOLTIP
        else:
            note = None
        self._multi_switch.set_sensitive(not split and not superseded)
        self._multi_switch.set_tooltip_text(
            note if note is not None else self._multi_switch_original_tooltip
        )
        multipass = exposure.get("multipass") if exposure is not None else None
        self._offset_row.set_sensitive(
            (multipass is not None) and not split and not superseded
        )
        self._offset_row.set_tooltip_text(
            note if note is not None else self._offset_row_original_tooltip
        )

    def _on_offset_changed(self, row, param):
        if self._loading:
            return
        value = int(row.get_value())
        self._offset_default = value
        exposure = self._selected_exposure()
        if exposure is not None and exposure.get("multipass") is not None:
            exposure["multipass"] = value

    def _on_levels_changed(self, black, mid, white):
        if self._loading:
            return
        exposure = self._selected_exposure()
        if exposure is not None:
            exposure["levels"] = clamp_levels(black, mid, white)

    def _on_profile_changed(self, dropdown, param):
        if self._loading:
            return
        exposure = self._selected_exposure()
        if exposure is None:
            return
        index = int(dropdown.get_selected())
        exposure["profile"] = (
            self._profile_ids[index]
            if 0 <= index < len(self._profile_ids)
            else None
        )

    def _on_sharpen_changed(self, row, param):
        if self._loading:
            return
        exposure = self._selected_exposure()
        if exposure is not None:
            exposure["sharpen"] = float(row.get_value())

    def _on_grain_changed(self, row, param):
        if self._loading:
            return
        exposure = self._selected_exposure()
        if exposure is not None:
            exposure["grain"] = int(row.get_value())

    def _on_heal_toggled(self, row, param):
        if self._loading:
            return
        exposure = self._selected_exposure()
        if exposure is None:
            return
        exposure["heal"] = bool(row.get_active())
        self._heal_sensitivity_row.set_sensitive(exposure["heal"])

    def _on_heal_sensitivity_changed(self, row, param):
        if self._loading:
            return
        exposure = self._selected_exposure()
        if exposure is not None:
            exposure["heal_sensitivity"] = int(row.get_value())

    def _format_gains(self, gains):
        r, g, b = gains
        return f"R {r:.2f} · G {g:.2f} · B {b:.2f}"

    def _update_wb_row(self, exposure):
        gains = (exposure or {}).get("wb_gains")
        if gains:
            self._wb_row.set_subtitle(self._format_gains(gains))
        elif self._default_wb_gains:
            self._wb_row.set_subtitle(
                f"None — new exposures use {self._format_gains(self._default_wb_gains)}"
            )
        else:
            self._wb_row.set_subtitle("None — use the Pick Color tool")

    def _on_wb_reset(self, button):
        exposure = self._selected_exposure()
        if exposure is not None:
            exposure["wb_gains"] = None
        self._update_wb_row(exposure)
        self.set_status("White balance removed from the selected exposure.")

    def _on_save_recipe(self, button):
        """Save Settings to Capture (issue #74): a NEW sidecar file."""
        exposure = self._selected_exposure()
        capture = exposure.get("capture_path") if exposure else None
        if not capture:
            return
        try:
            rec = recipe.exposure_to_recipe(
                exposure, source=recipe.source_from_file(capture)
            )
            recipe.save_sidecar(rec, capture)
        except (OSError, ValueError) as exc:
            self._toast(f"Settings could not be saved: {exc}")
            return
        self._toast(f"Settings saved beside {Path(capture).name}")

    def _on_load_recipe_clicked(self, button):
        """Pick a capture whose saved settings to apply (issue #74)."""
        dialog = Gtk.FileChooserNative(
            title="Choose a capture with saved settings",
            action=Gtk.FileChooserAction.OPEN,
            transient_for=self,
        )
        image_filter = Gtk.FileFilter()
        image_filter.set_name("TIFF captures")
        image_filter.add_pattern("*.tiff")
        image_filter.add_pattern("*.tif")
        dialog.add_filter(image_filter)
        dialog.connect("response", self._on_load_recipe_chosen)
        self._load_dialog = dialog  # keep a reference while it is open
        dialog.show()

    def _on_load_recipe_chosen(self, dialog, response):
        path = None
        if response == Gtk.ResponseType.ACCEPT and dialog.get_file() is not None:
            path = dialog.get_file().get_path()
        dialog.destroy()
        self._load_dialog = None
        if path:
            self.apply_saved_settings(path)

    def apply_saved_settings(self, image_path):
        """Apply ``image_path``'s sidecar to the selected exposure.

        A missing or unreadable sidecar falls back to the default
        settings with a toast; it never raises (issue #74).
        """
        exposure = self._selected_exposure()
        if exposure is None:
            return
        name = Path(image_path).name
        loaded = recipe.load_sidecar(image_path)
        try:
            values = recipe.recipe_to_exposure(loaded["recipe"])
        except ValueError as exc:
            loaded = {"status": "corrupt", "message": str(exc)}
            values = dict(recipe.EXPOSURE_DEFAULTS)
        exposure.update(values)
        self._update_exposure_settings()
        if loaded["status"] == "loaded":
            self._toast(f"Settings loaded from {name}")
        elif loaded["status"] == "missing":
            self._toast(f"No saved settings for {name} — using defaults")
        else:
            self._toast(f"Saved settings for {name} could not be read — using defaults")

    # --- pick tool / readout --------------------------------------------

    def _sample_pixel(self, px_x, px_y):
        """RGB tuple under the preview-px point, or None outside."""
        if self._preview_image is None:
            return None
        width, height = self._preview_image.size
        x, y = int(px_x), int(px_y)
        if not (0 <= x < width and 0 <= y < height):
            return None
        pixel = self._preview_image.getpixel((x, y))
        return tuple(int(value) for value in pixel[:3])

    def _update_readout(self, px_x, px_y):
        sample = self._sample_pixel(px_x, px_y)
        dpi_x, dpi_y = self._canvas.get_dpi()
        mm_x = float(px_x) * MM_PER_INCH / float(dpi_x)
        mm_y = float(px_y) * MM_PER_INCH / float(dpi_y)
        if sample is None:
            self._readout_label.set_text("—")
            return
        r, g, b = sample
        self._readout_label.set_text(
            f"RGB({r}, {g}, {b}) at ({mm_x:.1f} mm, {mm_y:.1f} mm)"
        )

    def _on_canvas_motion(self, px_x, px_y):
        self._update_readout(px_x, px_y)

    def _on_pick(self, px_x, px_y):
        """Pick tool click: readout + "Use as white balance" (issue #55)."""
        sample = self._sample_pixel(px_x, px_y)
        self._update_readout(px_x, px_y)
        if sample is None:
            self._picked = None
            self._use_wb_button.set_sensitive(False)
            self.set_status("No preview pixel under that click.")
            return
        self._picked = sample
        self._use_wb_button.set_sensitive(True)
        r, g, b = sample
        self.set_status(
            f"Picked RGB({r}, {g}, {b}) — click \"Use as white balance\" "
            f"to store gains on the selected exposure."
        )

    def _on_use_wb(self, button):
        if self._picked is None:
            return
        try:
            gains = adjust.white_balance_gains(self._picked)
        except ValueError as exc:
            self.set_status(f"Could not compute white balance: {exc}")
            return
        exposure = self._selected_exposure()
        if exposure is not None:
            exposure["wb_gains"] = gains
            where = (
                f"Exposure {self._canvas.get_selected_index() + 1}"
            )
        else:
            # No selection: a window-level default applied to NEW
            # exposures (interaction spec, issue #55).
            self._default_wb_gains = gains
            self._canvas.default_wb_gains = gains
            where = "the window default for new exposures"
        self._update_wb_row(exposure)
        self.set_status(
            f"White-balance gains ({self._format_gains(gains)}) stored "
            f"on {where}."
        )

    # --- Test Scan -------------------------------------------------------

    def _on_test_scan(self, button):
        """Scan ONLY the selected exposure's box at its current settings."""
        exposure = self._selected_exposure()
        if exposure is None:
            self.set_status("Select an exposure to test-scan.")
            return
        if self.is_busy():
            self.set_status(
                "The scanner is busy — stop the running scan first."
            )
            return

        config = dict(self._scan_config)
        bounds = _source_bounds(config["source"])
        mm = mm_to_scan_area_v2(exposure.get("mm"), bounds)
        brightness = int(exposure.get("brightness") or 0)
        contrast = int(exposure.get("contrast") or 0)
        snapshot = dict(exposure)

        self._test_running = True
        self._set_session_ui(True)
        self.set_status(
            f"Test-scanning Exposure {self._canvas.get_selected_index() + 1}…"
        )
        self._toast("Test scan started")
        threading.Thread(
            target=self._test_scan_worker,
            args=(snapshot, mm, brightness, contrast, config),
            daemon=True,
        ).start()

    def _test_scan_worker(self, exposure, mm, brightness, contrast, config):
        try:
            capture = Path(str(TEST_SCAN_CAPTURE))
            capture.parent.mkdir(parents=True, exist_ok=True)
            acquire.scan_frame(
                str(capture),
                mm,
                brightness,
                contrast=contrast,
                resolution=config["resolution"],
                source=config["source"],
                film_type=config["film_type"],
            )
            with Image.open(capture) as im:
                im.load()
                adjusted, steps = apply_exposure_adjustments(im, exposure)
            if steps:
                result_path = Path(str(TEST_SCAN_RESULT))
                adjusted.save(result_path, format="TIFF")
            else:
                result_path = capture
            GLib.idle_add(
                self._test_scan_done,
                str(result_path), steps, brightness, contrast,
            )
        except Exception as exc:
            GLib.idle_add(self._test_scan_failed, str(exc))

    def _test_scan_done(self, result_path, steps, brightness, contrast):
        self._test_running = False
        self._set_session_ui(False)
        adjustments = ", ".join(steps) if steps else "none"
        self.set_status(f"Test scan ready: {result_path}")
        self._toast("Test scan ready")

        window = Adw.Window(title="Test Scan — Densilume Studio")
        window.set_default_size(900, 700)
        window.set_transient_for(self)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        box.set_margin_top(12)
        box.set_margin_bottom(12)
        box.set_margin_start(12)
        box.set_margin_end(12)

        picture_scroll = Gtk.ScrolledWindow()
        picture_scroll.set_policy(
            Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC
        )
        picture_scroll.set_vexpand(True)
        picture_scroll.set_child(Gtk.Picture.new_for_filename(result_path))
        box.append(picture_scroll)

        settings_label = Gtk.Label(
            label=(
                f"brightness {brightness:+d}, contrast {contrast:+d} — "
                f"software adjustments: {adjustments}"
            )
        )
        settings_label.set_halign(Gtk.Align.START)
        box.append(settings_label)

        note_label = Gtk.Label(
            label=(
                "Originals are never modified — this test file is a "
                "disposable copy in ~/.cache/densilume/."
            )
        )
        note_label.set_halign(Gtk.Align.START)
        note_label.add_css_class("dim-label")
        box.append(note_label)

        window.set_content(box)
        window.present()
        self._test_window = window

    def _test_scan_failed(self, message):
        self._test_running = False
        self._set_session_ui(False)
        self.set_status(f"Test scan failed: {message}")
        self._toast("Test scan failed")

    # --- Scan Selected Exposures (issue #46 flow, moved here in #55) -----

    def _on_split_toggled(self, check):
        """Toggle "Scan once, split into exposures" (issue #107).

        While the option is on, the per-exposure brightness, contrast,
        multi-pass and multi-sampling controls are insensitive and
        explain why: they are scanner capture settings (or need several
        captures) and cannot apply to one shared capture. Turning the
        option off restores the controls and their tooltips exactly.
        The worker path additionally hard-ignores stale values in split
        mode (capture 0/0, single pass).
        """
        split = bool(check.get_active())
        for widget, (original, note) in self._capture_control_tooltips.items():
            widget.set_sensitive(not split)
            widget.set_tooltip_text(note if split else original)
        # The multi-pass controls answer to split mode AND to
        # multi-sampling superseding them (issues #107/#106) — composed
        # here so a stale multipass value can never re-enable them.
        self._update_multipass_controls()

    def _on_scan_exposures(self, button):
        """Scan every ticked exposure to its own file."""
        selected = self._checked_exposures()
        if selected is None:
            return
        self._begin_exposure_session(selected, post=None)

    def _on_scan_archive(self, button):
        """Scan & Archive (issue #105): scan, optionally convert, archive.

        Runs the same per-exposure scan flow, then — per finished scan
        — optionally converts with the engine chosen in "Convert with:"
        (results into ``converted/``) and archives the scan plus its
        converted positive (when one exists) into ``archive/``. A
        convert or archive failure never loses the scans: it lands in
        the session's errors and the rest continues.
        """
        selected = self._checked_exposures()
        if selected is None:
            return
        index = int(self._engine_dropdown.get_selected())
        adapter = None
        if 1 <= index <= len(self._engine_adapters):
            adapter = self._engine_adapters[index - 1]
        self._begin_exposure_session(selected, post={"adapter": adapter})

    def _checked_exposures(self):
        """The ticked (index, exposure) pairs, or None + honest status."""
        if self.is_busy():
            self.set_status(
                "The scanner is busy — stop the running scan first."
            )
            return None
        selected = [
            (index, exposure)
            for index, exposure in enumerate(self._canvas.exposures)
            if exposure.get("checked")
        ]
        if not selected:
            self.set_status(
                "No exposures selected — tick at least one exposure (or "
                "draw boxes by hand) before scanning."
            )
            return None
        return selected

    def _begin_exposure_session(self, selected, post=None):
        """Start the exposure worker for ``selected`` (post optional)."""
        output = Path(
            self._scan_config.get("output_path")
            or "/tmp/densilume_scan.tiff"
        )
        batch_name = sanitize_batch_name(
            self._scan_config.get("batch_name") or ""
        )
        if batch_name:
            # Named batch (issue #105): everything lands in a folder
            # named after the batch, next to the chosen output path.
            out_dir = str(output.parent / batch_name)
        else:
            out_dir = str(output.parent)
        stem = output.stem
        depth_id = self._scan_config.get("depth_id") or "8"
        resolution = int(self._scan_config.get("resolution") or 400)
        source = self._scan_config.get("source") or "Flatbed"
        film_type = self._scan_config.get("film_type")

        self._session_running = True
        self._stop_requested = False
        self._set_session_ui(True)
        self._start_progress()
        split = bool(self._split_check.get_active())
        if split:
            self._toast(
                f"Scanning once — splitting into {len(selected)} files"
                + (" and archiving" if post is not None else "")
            )
        elif post is None:
            self._toast(f"Scanning {len(selected)} exposures — one file each")
        else:
            self._toast(
                f"Scanning and archiving {len(selected)} exposures"
            )

        threading.Thread(
            target=(
                self._split_exposure_worker if split else self._exposure_worker
            ),
            args=(
                selected, out_dir, stem, depth_id,
                resolution, source, film_type, _source_bounds(source),
                batch_name, post,
            ),
            daemon=True,
        ).start()

    def _exposure_worker(
        self, selected, out_dir, stem, depth_id, resolution, source,
        film_type, bounds, batch_name="", post=None,
    ):
        """Background thread: one ``acquire.scan_frame`` call per pass.

        Per the plan correction for issue #46 the loop drives
        ``acquire.scan_frame`` per exposure per pass so every exposure
        carries its own brightness/contrast; naming, ``_pN`` pass
        suffixes, the stop check and progress are managed here. The
        stop flag is checked before every pass/exposure: the scan in
        progress finishes, the stop lands between items. One
        exposure's failure is recorded and the rest continue.

        Issue #55 adds the per-exposure software adjustments: after
        the capture (or multi-pass merge) each exposure's adjustments
        run in the fixed order and are written to a NEW
        ``{stem}_exposureNN_adjusted.tiff`` — the captures stay
        untouched and the adjusted file feeds the depth conversion.

        Issue #105 adds named batches: with ``batch_name`` set the
        files are ``<name>_NNN.tiff`` plus the same suffixes in
        ``out_dir`` (the batch folder), one persistent counter index
        per exposure reserved at write time. ``post`` (Scan & Archive)
        optionally converts and archives the finished scans after the
        loop — its failures land in ``errors`` and never lose a scan.

        Issue #106 adds multi-sampling: when the exposure sets
        ``multisample`` (2/4/8) it SUPERSEDES multi-pass (stale
        multipass values are hard-ignored and their controls greyed
        out) — one ``acquire.scan_frames`` call captures N passes at
        IDENTICAL settings into ``<base>_p1.._pN.tiff`` and
        ``hdr.average_passes`` merges them into the session's
        ``target_path`` (the same seam multi-pass merges into). The
        merge report (per-pass alignment + noise estimate) lands in
        the session info as ``"multisample"`` entries; no sidecar
        files are written. With ``multisample`` unset every behavior
        is byte-identical to before.
        """
        outputs = []
        output_nns = []
        errors = []
        settings_used = []
        multisample_reports = []
        captures = []
        stopped = False
        multipass_used = False
        total = len(selected)

        try:
            if batch_name:
                Path(out_dir).mkdir(parents=True, exist_ok=True)
            for nn, (_index, exposure) in enumerate(selected, start=1):
                if self._stop_requested:
                    stopped = True
                    break
                mm = mm_to_scan_area_v2(exposure.get("mm"), bounds)
                brightness = int(exposure.get("brightness") or 0)
                contrast = int(exposure.get("contrast") or 0)
                multisample = exposure.get("multisample")
                if multisample is not None:
                    # Multi-sampling supersedes multi-pass (issue #106)
                    # — stale multipass values are hard-ignored.
                    multipass = None
                else:
                    multipass = exposure.get("multipass")

                if batch_name:
                    # Named batch (issue #105): one persistent index
                    # per exposure, reserved at write time.
                    base = batch_base_name(
                        batch_name, self._reserve_batch_index(batch_name)
                    )
                else:
                    base = f"{stem}_exposure{nn:02d}"
                final_path = os.path.join(out_dir, f"{base}.tiff")
                if depth_id != "8":
                    # Same convention as the single-scan flow: the
                    # 8-bit product keeps a _capture8 name and the
                    # deep file takes the exposure's final name.
                    target_path = os.path.join(
                        out_dir, f"{base}_capture8.tiff"
                    )
                else:
                    target_path = final_path

                try:
                    if multisample is not None:
                        # Noise reduction by averaging N identical
                        # passes (issue #106): ONE scan_frames call
                        # captures all N passes at identical settings
                        # (the compact int form when contrast is 0),
                        # and the naming seam keeps <base>_p1.._pN.tiff.
                        pass_count = int(multisample)
                        pass_spec = (
                            brightness
                            if contrast == 0
                            else {"brightness": brightness, "contrast": contrast}
                        )
                        GLib.idle_add(
                            self.set_status,
                            f"Scanning exposure {nn} of {total} — "
                            f"{pass_count} passes for noise reduction…",
                        )
                        outcome = acquire.scan_frames(
                            [mm],
                            single_frame_output_pattern(out_dir, base),
                            passes=tuple(pass_spec for _ in range(pass_count)),
                            resolution=resolution,
                            source=source,
                            film_type=film_type,
                            stop_check=lambda: self._stop_requested,
                        )
                        frame = (outcome.get("frames") or [{}])[0]
                        if frame.get("error"):
                            if (
                                frame["error"] == "cancelled"
                                or outcome.get("stopped")
                            ):
                                stopped = True
                                break
                            errors.append(
                                (nn, f"scan failed: {frame.get('error')}")
                            )
                            continue
                        scanned = list(frame.get("files") or [])
                        if len(scanned) != pass_count:
                            errors.append(
                                (
                                    nn,
                                    f"scan wrote {len(scanned)} of "
                                    f"{pass_count} passes",
                                )
                            )
                            continue
                    else:
                        if multipass is not None:
                            pass_paths = (
                                os.path.join(out_dir, f"{base}_p1.tiff"),
                                os.path.join(out_dir, f"{base}_p2.tiff"),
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
                                self.set_status,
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

                    if multisample is not None:
                        average = hdr.average_passes(
                            scanned, target_path, mode="mean"
                        )
                        if not average.get("success"):
                            errors.append(
                                (nn, f"merge failed: {average.get('error')}")
                            )
                            continue
                        multisample_reports.append(
                            {"exposure": nn, **(average.get("report") or {})}
                        )
                    elif multipass is not None:
                        merge = hdr.merge_passes(scanned, target_path)
                        if not merge.get("success"):
                            errors.append(
                                (nn, f"merge failed: {merge.get('error')}")
                            )
                            continue
                        multipass_used = True

                    # Software adjustments (issue #55) — NEW file, the
                    # capture is never modified.
                    adjusted_path = None
                    steps = []
                    with Image.open(target_path) as im:
                        im.load()
                        adjusted_image, steps = apply_exposure_adjustments(
                            im, exposure
                        )
                    if steps:
                        adjusted_path = os.path.join(
                            out_dir, f"{base}_adjusted.tiff"
                        )
                    _sidecar, sidecar_error = write_adjusted_outputs(
                        exposure,
                        target_path,
                        adjusted_image,
                        adjusted_path or os.path.join(out_dir, f"{base}_adjusted.tiff"),
                        steps,
                    )
                    if sidecar_error:
                        errors.append((nn, sidecar_error))
                    captures.append((exposure, target_path))
                    pipeline_input = adjusted_path or target_path

                    if depth_id != "8":
                        conversion = depth.convert_depth(
                            pipeline_input, final_path, depth_id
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

                    if depth_id != "8":
                        outputs.append(final_path)
                    else:
                        outputs.append(pipeline_input)
                    output_nns.append(nn)
                    summary = (
                        f"exposure {nn}: brightness {brightness:+d}, "
                        f"contrast {contrast:+d}"
                    )
                    if multisample is not None:
                        summary += (
                            f", noise reduction: averaged {pass_count} passes"
                        )
                    elif multipass is not None:
                        summary += f", multi-pass offset {int(multipass):+d}"
                    if steps:
                        summary += ", adjustments: " + ", ".join(steps)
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
                    "multisample": multisample_reports,
                    "settings_used": settings_used,
                    "captures": captures,
                    "session_error": str(exc),
                    "post": None,
                },
            )
            return

        # Scan & Archive (issue #105): convert (optional) + archive
        # each finished scan. Failures never lose the scans — they are
        # recorded in errors and the rest continues.
        post_info = None
        if post is not None and outputs:
            post_info = self._archive_scans(
                output_nns, outputs, post, out_dir, errors
            )

        GLib.idle_add(
            self._exposure_session_done,
            outputs,
            errors,
            {
                "stopped": stopped,
                "total": total,
                "depth_id": depth_id,
                "multipass_used": multipass_used,
                "multisample": multisample_reports,
                "settings_used": settings_used,
                "captures": captures,
                "session_error": None,
                "post": post_info,
            },
        )

    def _split_exposure_worker(
        self, selected, out_dir, stem, depth_id, resolution, source,
        film_type, bounds, batch_name="", post=None,
    ):
        """Background thread: ONE capture, cropped per exposure (#107).

        "Scan once, split into exposures": exactly ONE
        ``acquire.scan_frame`` call covers the union bounding box of
        the ticked exposures' mm boxes (each clamped to the source
        bounds exactly like the per-exposure path) at the session's
        resolution/source/film type, with brightness 0 and contrast 0
        — per-exposure scanner settings cannot vary within one
        capture, and multi-pass and multi-sampling (issue #106) need
        several captures, so neither applies here (stale values are
        hard-ignored). The capture is
        KEPT as ``<first base>_splitsource.tiff`` next to the outputs
        (originals are sacred) and cropped READ-ONLY via
        ``framedetect.extract_frame`` into each exposure's normal
        output name — the SAME naming seam as the per-exposure path
        (issue #105 batch indices or ``{stem}_exposureNN``, with the
        ``_capture8`` convention when depth != "8"). The per-exposure
        software adjustments, ``_adjusted`` file and depth conversion
        then run unchanged. ``post`` (Scan & Archive) archives the
        crops exactly as before.

        Stop is honest: before the capture starts it ends the session
        with nothing scanned; once the capture exists every crop is
        produced from it (crops are free) and the status says the
        capture completed and was split into N files.
        """
        outputs = []
        output_nns = []
        errors = []
        settings_used = []
        captures = []
        stopped = False
        total = len(selected)
        split_info = {
            "split": True,
            "crops": 0,
            "split_stopped_during_capture": False,
        }

        try:
            if self._stop_requested:
                # Stop before the capture starts: nothing is scanned.
                stopped = True
            else:
                if batch_name:
                    Path(out_dir).mkdir(parents=True, exist_ok=True)

                # Union bounding box of the ticked exposures' mm
                # boxes, each clamped to the source bounds by the
                # same seam the per-exposure path uses.
                clamped = [
                    mm_to_scan_area_v2(exposure.get("mm"), bounds)
                    for _index, exposure in selected
                ]
                left = min(box[0] for box in clamped)
                top = min(box[1] for box in clamped)
                right = max(box[0] + box[2] for box in clamped)
                bottom = max(box[1] + box[3] for box in clamped)
                union_mm = (left, top, right - left, bottom - top)

                if self._stop_requested:
                    stopped = True
                else:
                    # The kept capture carries the naming base
                    # reserved for the FIRST exposure of the session.
                    if batch_name:
                        first_base = batch_base_name(
                            batch_name, self._reserve_batch_index(batch_name)
                        )
                    else:
                        first_base = f"{stem}_exposure01"
                    split_path = os.path.join(
                        out_dir, f"{first_base}_splitsource.tiff"
                    )

                    GLib.idle_add(
                        self.set_status,
                        f"Scanning once over the {total} ticked "
                        "exposure(s)…",
                    )
                    # Exactly ONE capture for the whole session.
                    acquire.scan_frame(
                        split_path,
                        union_mm,
                        0,
                        contrast=0,
                        resolution=resolution,
                        source=source,
                        film_type=film_type,
                    )
                    split_info["split_stopped_during_capture"] = bool(
                        self._stop_requested
                    )

                    with Image.open(split_path) as capture:
                        capture_width, capture_height = capture.size

                    for nn, ((_index, exposure), mm) in enumerate(
                        zip(selected, clamped), start=1
                    ):
                        # The existing naming seam, exactly.
                        if batch_name:
                            base = (
                                first_base
                                if nn == 1
                                else batch_base_name(
                                    batch_name,
                                    self._reserve_batch_index(batch_name),
                                )
                            )
                        else:
                            base = f"{stem}_exposure{nn:02d}"
                        final_path = os.path.join(out_dir, f"{base}.tiff")
                        if depth_id != "8":
                            target_path = os.path.join(
                                out_dir, f"{base}_capture8.tiff"
                            )
                        else:
                            target_path = final_path

                        try:
                            x0, y0, x1, y1 = framedetect.mm_box_to_px(
                                mm, (union_mm[0], union_mm[1]), resolution
                            )
                            box = {
                                "x0": max(0, min(x0, capture_width)),
                                "y0": max(0, min(y0, capture_height)),
                                "x1": max(0, min(x1, capture_width)),
                                "y1": max(0, min(y1, capture_height)),
                            }
                            crop = framedetect.extract_frame(
                                split_path, box, target_path
                            )
                            if not crop.get("success"):
                                errors.append(
                                    (nn, f"crop failed: {crop.get('error')}")
                                )
                                continue
                            split_info["crops"] += 1

                            # Software adjustments (issue #55) — NEW
                            # file, the crop is never modified.
                            adjusted_path = None
                            steps = []
                            with Image.open(target_path) as im:
                                im.load()
                                adjusted_image, steps = (
                                    apply_exposure_adjustments(im, exposure)
                                )
                            if steps:
                                adjusted_path = os.path.join(
                                    out_dir, f"{base}_adjusted.tiff"
                                )
                            _sidecar, sidecar_error = write_adjusted_outputs(
                                exposure,
                                target_path,
                                adjusted_image,
                                adjusted_path
                                or os.path.join(out_dir, f"{base}_adjusted.tiff"),
                                steps,
                            )
                            if sidecar_error:
                                errors.append((nn, sidecar_error))
                            captures.append((exposure, target_path))
                            pipeline_input = adjusted_path or target_path

                            if depth_id != "8":
                                conversion = depth.convert_depth(
                                    pipeline_input, final_path, depth_id
                                )
                                if not conversion.get("success"):
                                    errors.append(
                                        (
                                            nn,
                                            f"depth conversion failed: "
                                            f"{conversion.get('error')} — "
                                            f"the 8-bit capture is preserved "
                                            f"at {target_path}",
                                        )
                                    )
                                    continue

                            if depth_id != "8":
                                outputs.append(final_path)
                            else:
                                outputs.append(pipeline_input)
                            output_nns.append(nn)
                            summary = (
                                f"exposure {nn}: cropped from the single "
                                "capture (scanner brightness/contrast and "
                                "multi-pass not applied)"
                            )
                            if steps:
                                summary += ", adjustments: " + ", ".join(steps)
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
                    "multipass_used": False,
                    "settings_used": settings_used,
                    "captures": captures,
                    "session_error": str(exc),
                    "post": None,
                    **split_info,
                },
            )
            return

        # Scan & Archive (issue #105): identical post-step on the crops.
        post_info = None
        if post is not None and outputs:
            post_info = self._archive_scans(
                output_nns, outputs, post, out_dir, errors
            )

        GLib.idle_add(
            self._exposure_session_done,
            outputs,
            errors,
            {
                "stopped": stopped,
                "total": total,
                "depth_id": depth_id,
                "multipass_used": False,
                "settings_used": settings_used,
                "captures": captures,
                "session_error": None,
                "post": post_info,
                **split_info,
            },
        )

    def _reserve_batch_index(self, batch) -> int:
        """One index per exposure for a named batch (issue #105).

        Persisted through the settings store so numbering continues
        across scans and app sessions; without settings it falls back
        to the same single counter implementation in memory.
        """
        if self._settings is not None:
            return self._settings.reserve_batch_index(batch)
        return reserve_batch_index(self._batch_counters, batch)

    def _archive_scans(self, output_nns, outputs, post, out_dir, errors):
        """Scan & Archive post-step (issue #105) — worker thread only.

        Per finished scan: optionally convert with the engine chosen
        in "Convert with:" (``run_with_recovery``; results into
        ``converted/``), then ``export_scan`` into a fresh
        ``archive/<scan base>/`` folder — one archive folder per scan
        so repeated runs never overwrite each other (the Export pane's
        promise). With no engine (or a failed conversion) only the
        original is archived and the manifest records no positive.
        Every failure is appended to ``errors``; the scans themselves
        stay untouched on disk.
        """
        adapter = (post or {}).get("adapter")
        converted_dir = os.path.join(out_dir, "converted")
        archive_root = os.path.join(out_dir, "archive")
        archived = 0
        converted = 0
        for nn, scan_path in zip(output_nns, outputs):
            positive = None
            adapter_results = {}
            if adapter is not None:
                try:
                    result = run_with_recovery(
                        adapter, scan_path, converted_dir
                    )
                    adapter_results[adapter.name] = result
                    if result.exit_code == 0 and result.outputs:
                        positive = result.outputs[0]
                        converted += 1
                    else:
                        errors.append(
                            (
                                nn,
                                f"conversion with {adapter.name} failed: "
                                + (
                                    "; ".join(result.warnings)
                                    or f"exit code {result.exit_code}"
                                ),
                            )
                        )
                except Exception as exc:
                    errors.append(
                        (nn, f"conversion with {adapter.name} failed: {exc}")
                    )
            try:
                result = export_scan(
                    original_path=scan_path,
                    selected_output_path=positive,
                    output_dir=os.path.join(
                        archive_root, Path(scan_path).stem
                    ),
                    adapter_results=adapter_results,
                )
                if result.get("success"):
                    archived += 1
                else:
                    errors.append(
                        (
                            nn,
                            "archive failed: "
                            + "; ".join(
                                result.get("errors") or ["unknown error"]
                            ),
                        )
                    )
            except Exception as exc:
                errors.append((nn, f"archive failed: {exc}"))
        return {
            "engine": adapter.name if adapter is not None else None,
            "converted": converted,
            "archived": archived,
            "converted_dir": converted_dir,
            "archive_root": archive_root,
        }

    def _exposure_session_done(self, outputs, errors, info):
        """Idle callback: the session ended — honest summary + routing."""
        self._session_running = False
        self._stop_progress()
        self._set_session_ui(False)

        for exposure, capture in info.get("captures") or ():
            exposure["capture_path"] = capture  # for Save Settings (issue #74)
        self._update_exposure_settings()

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
            if info.get("split"):
                crops = int(info.get("crops") or 0)
                if info.get("split_stopped_during_capture"):
                    parts.append(
                        f"the capture completed and was split into {crops} "
                        "files"
                    )
                else:
                    parts.append(
                        f"one capture was split into {crops} files — scanner "
                        "brightness/contrast and multi-pass were not applied"
                    )
            if info.get("multipass_used"):
                parts.append(
                    "multi-pass exposures were brightness-shifted, "
                    "auto-aligned and merged in software (pass files kept)"
                )
            multisample = info.get("multisample") or []
            if multisample:
                distinct = sorted(
                    {int(entry.get("pass_count") or 0) for entry in multisample}
                )
                parts.append(
                    "multi-sampled exposures: identical passes aligned "
                    "and averaged in software — the random part of the "
                    "noise falls by about the square root of "
                    + "/".join(str(count) for count in distinct)
                    + " (pass files kept)"
                )
            if depth_id != "8":
                parts.append(
                    f"output depth: {depth.DEPTH_LABELS.get(depth_id, depth_id)}; "
                    "the 8-bit captures are preserved as *_capture8.tiff"
                )
        else:
            parts.append("No exposures were scanned")
        post = info.get("post")
        if post:
            if post.get("engine"):
                parts.append(
                    f"converted with {post['engine']} into "
                    f"{post['converted_dir']}"
                )
            parts.append(
                f"archived {post['archived']} scan(s) to "
                f"{post['archive_root']}"
            )
        if stopped:
            if info.get("split"):
                parts.append(
                    "stopped before the capture started — nothing was scanned"
                )
            else:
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

        self.set_status("; ".join(parts))
        if stopped:
            self._toast("Scan session stopped")
        elif outputs:
            self._toast(f"Scan session finished — {len(outputs)} file(s)")
        else:
            self._toast("Scan session finished")

        # Routing: exactly one output feeds the Convert page like a
        # completed scan; several go to the Queue page — the Scan page's
        # completion callback decides (unchanged behavior).
        if self._on_scan_completed is not None and outputs:
            self._on_scan_completed(list(outputs))

    def request_stop(self):
        """Ask the running session to stop (Stop / Escape).

        Honest like the Convert page's Escape: the flag is consulted
        between passes/exposures, so the scan in progress finishes.
        """
        self._stop_requested = True
        if self._session_running:
            self.set_status(
                "Stopping — the scan in progress will finish, then the "
                "session ends."
            )
            self._toast("Stopping after the current scan…")

    def _on_stop_clicked(self, button):
        self.request_stop()

    def _on_key_pressed(self, controller, keyval, keycode, state):
        """Escape requests a stop while a session runs."""
        if keyval == Gdk.KEY_Escape and self._session_running:
            self.request_stop()
            return True
        return False

    def _set_session_ui(self, running):
        """Busy state: at most one scanner user at a time."""
        self._test_scan_button.set_sensitive(not running)
        self._scan_exposures_button.set_sensitive(not running)
        self._scan_archive_button.set_sensitive(not running)
        self._engine_dropdown.set_sensitive(not running)
        self._split_check.set_sensitive(not running)
        self._stop_button.set_sensitive(running)
        self._add_button.set_sensitive(not running)
        if running:
            self._start_progress()
        else:
            self._stop_progress()

    # --- status + progress ----------------------------------------------

    def set_status(self, text):
        self._status_label.set_text(text)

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
