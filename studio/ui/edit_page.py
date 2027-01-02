"""The Edit pane: edit existing TIFFs without a scanner (issue #75, PAR-05).

Develop's Edit view in the main window (Ctrl+3; issue #257, it was the
eighth page, Ctrl+8, until then). It opens
files from Library, Convert, Compare and its own ``Open Files…`` button,
shows a live preview on a pan/zoom canvas and saves **new** files:

``Save Edited Copy`` writes ``<stem>_edited.tiff`` (the first free
``-2``, ``-3``, … name) plus the source's settings sidecar — the
original bytes are never touched (:mod:`studio.edit_io`). Settings
history is per open file: ``Ctrl+Z`` / ``Ctrl+Shift+Z`` undo and redo
exact recipe states (decision E6). ``Copy Settings`` / ``Paste
Settings`` / ``Presets`` come from :mod:`studio.ui.recipe_toolbar`.

Live preview reuses the issue #73 controller
(:class:`studio.ui.live_preview.LivePreviewController`): one debounced,
generation-checked render on a worker thread per burst of edits.

Extension seams (issue #75): the page loads the bundled extension
modules at construction (:data:`EXTENSION_MODULES`; each may define
``attach_to_edit_page(page)``) and offers them a small public API —
``settings``, ``canvas``, ``get_current_base``, ``commit_recipe``,
``focus_tool``, ``add_canvas_tool``, ``add_header_widget``,
``register_opener``, ``add_current_changed_callback`` and (issue #81)
``add_render_callback``. With no extension module installed the pane
behaves exactly as before.

Issue: https://github.com/NRC2021/densilume/issues/75

Run from the repo root:

    xvfb-run -a python3 -m unittest tests.test_edit_page -v
"""

import importlib
import json
import threading
import traceback
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, GLib, Gtk  # noqa: E402
from PIL import Image  # noqa: E402
from gi.repository import Pango  # noqa: E402

from .. import adjust, edit_io, presets  # noqa: E402
from ..depth import narrow_to_8bit, usable_dpi  # noqa: E402
from ..recipe_edit import RecipeHistory, merge_transferable_ops  # noqa: E402
from . import kit  # noqa: E402
from .a11y import set_accessible_label  # noqa: E402
from .adjust_panel import AdjustmentPanel  # noqa: E402
from .live_preview import LivePreviewController  # noqa: E402
from .pipette_controller import PipetteController  # noqa: E402
from .preview_canvas import PreviewCanvas, pil_to_texture  # noqa: E402
from .recipe_toolbar import RecipeToolbar  # noqa: E402
from .tools._common import ToolbarRow, settings_column  # noqa: E402

# --- fixed UI strings (plan §3 — copy these into the manual verbatim) ---

EMPTY_STATE_TEXT = "Open a TIFF to edit it. The original file is never changed."
OPEN_FILES_LABEL = "Open Files…"
SAVE_LABEL = "Save Edited Copy"
APPLY_ALL_LABEL = "Apply Preset to All Files…"
STOP_LABEL = "Stop"
UNDO_TOOLTIP = "Undo (Ctrl+Z)"
REDO_TOOLTIP = "Redo (Ctrl+Shift+Z)"
SAVE_OK_TEXT = "Saved {render_name} and its settings"
#: A save that succeeded with a note: the renderer's honest fallback
#: (e.g. a deep render written as 8-bit), a kept unreadable settings
#: file (issue #144), or an archive re-render that used a different
#: engine (issue #85 review). Before #144 a successful save dropped the
#: note.
SAVE_OK_NOTE_TEXT = SAVE_OK_TEXT + " — {message}"
SAVE_FAIL_TEXT = "Could not save: {message}"
#: The next step of the error banner after a failed save (issue #255).
SAVE_FAILED_NEXT_STEP = (
    "Check that the file's folder can be written and has free space, then "
    "click Save Edited Copy again."
)
#: Added to the shared progress sentence (``kit.FILES_SAVED``, issue #401)
#: when archives are open: a batch only saves files.
BATCH_SKIPPED_TEXT = "; {skipped} archive(s) skipped"

# --- wording shared with the Preview window (issue #73) -----------------

VIEW_AFTER = "After"
VIEW_BEFORE = "Before"
LIVE_PREVIEW_FAILED = "Live preview failed: {message}"

# --- minimal extra wording (honest labels only, per the standing rules) -

ZOOM_FIT_TOOLTIP = "Fit the image in the view"
ZOOM_100_TOOLTIP = "Show the image at its pixel size"
ZOOM_IN_TOOLTIP = "Zoom in"
ZOOM_OUT_TOOLTIP = "Zoom out"
VIEW_AFTER_TOOLTIP = "Show the file with its adjustments"
VIEW_BEFORE_TOOLTIP = "Show the file without adjustments"
# Accessible names begin with the words on the button (issue #384).
VIEW_AFTER_NAME = f"{VIEW_AFTER} (with adjustments)"
VIEW_BEFORE_NAME = f"{VIEW_BEFORE} (without adjustments)"
OPEN_FAILED_TEXT = "Could not open {file}: {message}"
#: The next step of the error banner after a file failed to open (#255).
OPEN_FAILED_NEXT_STEP = (
    "Check that the file is a readable TIFF scan, then open it again."
)
OPEN_SEVERAL_FAILED_TEXT = "{count} files could not be opened: {names}"
OPEN_SEVERAL_FAILED_NEXT_STEP = (
    "Open them one at a time to see why, and what to do about each."
)

#: The actions whose errors the banner keeps apart. A file that is in the
#: list but whose picture did not load has one of its own (_load_action).
OPEN_ACTION = "open"
SAVE_ACTION = "save"
#: ``Apply Preset to All Files…`` on the main window's status bar (#257).
BATCH_ACTIVITY = "edit preset"


def _load_action(path):
    return f"load {path}"


# --- the full-resolution view at pixel size (issue #98) -----------------

#: At this zoom or closer, the After view is rendered from the whole
#: file instead of the reduced live-preview copy (River, 2026-12-21).
FULL_RES_MIN_ZOOM = 1.0
FULL_RES_RENDERING_TEXT = "Rendering at full resolution…"
FULL_RES_SHOWN_TEXT = "Full resolution"
FULL_RES_FAILED_TEXT = "Full-resolution view failed: {message}"
NO_PRESETS_TEXT = "No presets saved yet"
NO_FILE_TEXT = "No file is open in Develop"
BATCH_DIALOG_HEADING = "Apply Preset to All Files…"
APPLY_LABEL = "Apply"

#: Extensions accepted as editable sources.
_TIFF_SUFFIXES = (".tif", ".tiff")

#: Extension modules loaded at page construction (issue #75). Each may
#: define ``attach_to_edit_page(page)``; a module that is not installed
#: is skipped.
EXTENSION_MODULES = (
    "studio.ui.retouch_brush",
    "studio.ui.guide",
    "studio.raw_archive",
    "studio.ui.densitometer_view",
)

#: Fallback preview dpi when the TIFF tag is missing or unusable.
_DEFAULT_DPI = (300.0, 300.0)

#: Delay after the last settings change before the history push and the
#: live render (the issue #73 debounce).
EDIT_DEBOUNCE_MS = 120


def _render_full(image, recipe, show_clipping=False):
    """The whole file through ``recipe`` at full resolution (issue #98).

    With ``show_clipping`` the clipped pixels are marked here as well
    (``ops.levels.overlay_clipping``), so the worker thread does that too:
    on the GTK thread it froze the window for about 0.3 s at 3200 dpi size
    (real-scan check, 2026-12-22). Looked up at call time, like the live
    preview's ``render_proxy``, so tests can patch ``studio.render.render``.
    """
    from .. import ops, render

    # The engines each op ran are recorded, as the live preview's render
    # does (issue #85 review), so the page can name what really ran.
    with ops.recording_engines() as engines:
        rendered = render.render(image, recipe)[0]
    if show_clipping:
        rendered = ops.levels.overlay_clipping(rendered)
    if rendered.mode != "RGB":
        # A grey file renders as "L"; the RGB copy for the texture is
        # made here too, so the GTK thread only makes the texture.
        rendered = rendered.convert("RGB")
    if engines:
        if rendered is image:  # never tag the caller's own image
            rendered = image.copy()
        rendered.info[ops.ENGINES_INFO_KEY] = dict(engines)
    return rendered




def _dpi_pair(info):
    """``(xdpi, ydpi)`` floats from a PIL info dict, or the fallback.

    A resolution that is not a positive, finite pair (a damaged 0/0 or
    1/0 tag included, #385) counts as none, by ``depth.usable_dpi``.
    """
    pair = usable_dpi(info.get("dpi"))
    if pair is None or len(pair) != 2:
        return _DEFAULT_DPI
    return pair


class EditPage(Gtk.Box):
    """Edit pane: file list, canvas and settings editor for open TIFFs.

    Per open file the page keeps ``{"target", "recipe", "history",
    "base", "dpi"}`` (``studio.recipe_edit.RecipeHistory``), so
    switching files keeps each file's unsaved settings for the session.
    """

    def __init__(self, settings=None, presets_dir=None, profiles_dir=None, **kwargs):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=12, **kwargs)
        self.set_margin_top(8)
        self.set_margin_bottom(8)
        self.set_margin_start(8)
        self.set_margin_end(8)
        self._settings = settings
        self._presets_dir = (
            presets_dir if presets_dir is not None else presets.default_presets_dir()
        )
        #: path str -> {"recipe", "history", "base", "dpi"}
        self._docs = {}
        self._order = []
        self._current = None
        self._applying = False
        self._edit_timer = None
        self._load_generation = 0
        self._stop_requested = False
        self._batch_running = False
        self._rows = {}
        #: [(opener, patterns, filter_name)] — issue #75 openers.
        self._openers = []
        #: Called with the current path (or None) after every switch.
        self._current_changed = []
        #: Called with every live render result, or None (issue #81).
        self._render_callbacks = []

        self._canvas = PreviewCanvas()
        self._canvas.set_tool("pan")  # never add exposures (this pane edits files)
        self._live = LivePreviewController(
            self._on_live_result, self._on_live_error, debounce_ms=0
        )
        # Issue #98: at pixel size the After view is the whole file
        # rendered at full resolution, on a worker thread.
        self._full_live = LivePreviewController(
            self._on_full_result,
            self._on_full_error,
            render_fn=self._render_full_view,
            start_worker=self._start_full_render,
            debounce_ms=0,
        )
        #: (key, texture) of the last full-resolution render, and the key
        #: of the one in flight. A key is (path, recipe JSON, Show
        #: clipping), so a cached render is reused only for the same view.
        self._full_shown = None
        self._full_pending = None
        #: Show clipping as of the latest full-render request; read by
        #: the worker (:meth:`_render_full_view`).
        self._full_clipping = False
        #: One full-size render runs at a time (:meth:`_start_full_render`):
        #: True while one runs, and the newest one asked for meanwhile, as
        #: ``(generation, work)``, or None.
        self._full_running = False
        self._full_waiting = None
        #: The last live-preview (proxy) texture and its box, so zooming
        #: back out can put it back without a new render.
        self._proxy_overlay = None
        self._canvas.add_zoom_listener(
            lambda _zoom: GLib.idle_add(self._on_zoom_changed)
        )
        self._panel = AdjustmentPanel(settings=settings, profiles_dir=profiles_dir)
        self._panel.connect("changed", self._on_panel_changed)
        # Show clipping (issue #77) is view-only: re-request the live
        # render so the overlay follows the current file and recipe.
        self._panel.connect("view-changed", lambda _panel: self._request_render())
        self._toolbar = RecipeToolbar(
            get_recipe=self._get_panel_recipe,
            set_recipe=self._on_settings_applied,
            notify=lambda message: kit.show_toast(self, message),
            presets_dir=self._presets_dir,
        )

        self._build_ui()
        # Issue #80: the panel's pipettes (neutral points, black/white
        # points) pick on this canvas; preview px == base px here. The
        # base is the full-size file, so a sample that needs a render
        # (Smart Heal, retouch) is read off the window thread (#298).
        self._pipettes = PipetteController(
            self._canvas,
            self._panel,
            get_image=self.get_current_base,
            get_box=self._pipette_box,
            set_status=self._set_status,
            background=True,
        )
        self._load_extensions()

    # --- UI construction -------------------------------------------------

    def _build_ui(self):
        # Errors (issue #255): top of the pane, full width, above the
        # file list and the editor.
        self._banner = kit.ErrorBanner(pane="Edit")
        self._open_failures = None  # a list while open_files runs
        self._opening_name = ""  # the file being opened, for that list
        self.append(self._banner)

        self._stack = Gtk.Stack()
        self._stack.set_hexpand(True)
        self._stack.set_vexpand(True)
        self.append(self._stack)

        # The empty pane carries its own ``Open Files…`` (issue #372): the
        # file-list button lives inside the editor, which stays hidden
        # until a file is open. Both buttons run the same chooser.
        empty = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        empty.set_halign(Gtk.Align.CENTER)
        empty.set_valign(Gtk.Align.CENTER)
        message = Gtk.Label(label=EMPTY_STATE_TEXT)
        message.add_css_class("dim-label")
        empty.append(message)
        empty_open = Gtk.Button(label=OPEN_FILES_LABEL)
        empty_open.set_halign(Gtk.Align.CENTER)
        empty_open.add_css_class("suggested-action")
        empty_open.add_css_class("pill")
        empty_open.connect("clicked", self._on_open_files_clicked)
        set_accessible_label(empty_open, OPEN_FILES_LABEL)
        empty.append(empty_open)
        self._stack.add_named(empty, "empty")

        editor = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self._stack.add_named(editor, "editor")
        self._stack.set_visible_child_name("empty")

        editor.append(self._build_file_column())
        editor.append(self._build_canvas_column())
        editor.append(self._build_settings_column())

    def _build_file_column(self):
        column = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        column.set_size_request(180, -1)

        open_button = Gtk.Button(label=OPEN_FILES_LABEL)
        open_button.connect("clicked", self._on_open_files_clicked)
        set_accessible_label(open_button, OPEN_FILES_LABEL)
        column.append(open_button)

        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_vexpand(True)
        self._file_list = Gtk.ListBox()
        self._file_list.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self._file_list.add_css_class("navigation-sidebar")
        self._file_list.connect("row-selected", self._on_row_selected)
        scroll.set_child(self._file_list)
        column.append(scroll)
        return column

    def _build_canvas_column(self):
        column = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        column.set_hexpand(True)

        # Goes on to a second line when the window is narrow (#406).
        toolbar = ToolbarRow()
        for icon, tooltip, handler in (
            ("zoom-fit-best-symbolic", ZOOM_FIT_TOOLTIP, self._on_zoom_fit),
            ("zoom-original-symbolic", ZOOM_100_TOOLTIP, self._on_zoom_100),
            ("zoom-in-symbolic", ZOOM_IN_TOOLTIP, self._on_zoom_in),
            ("zoom-out-symbolic", ZOOM_OUT_TOOLTIP, self._on_zoom_out),
        ):
            button = Gtk.Button(icon_name=icon)
            button.set_tooltip_text(tooltip)
            set_accessible_label(button, tooltip)
            button.connect("clicked", handler)
            toolbar.append(button)

        toolbar.append(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL))
        self._view_buttons = {}
        first = None
        for mode, label, tooltip, name in (
            ("after", VIEW_AFTER, VIEW_AFTER_TOOLTIP, VIEW_AFTER_NAME),
            ("before", VIEW_BEFORE, VIEW_BEFORE_TOOLTIP, VIEW_BEFORE_NAME),
        ):
            button = Gtk.ToggleButton(label=label)
            button.set_tooltip_text(tooltip)
            set_accessible_label(button, name)
            button.connect("toggled", self._on_view_toggled, mode)
            if first is None:
                first = button
            else:
                button.set_group(first)
            toolbar.append(button)
            self._view_buttons[mode] = button
        self._view_buttons["after"].set_active(True)

        self._full_res_label = Gtk.Label(label="")
        self._full_res_label.add_css_class("dim-label")
        self._full_res_label.set_visible(False)
        toolbar.append(self._full_res_label)

        self._canvas_toolbar = toolbar
        column.append(toolbar)
        self._canvas.set_vexpand(True)
        self._canvas.set_hexpand(True)
        column.append(self._canvas)
        return column

    def _build_settings_column(self):
        column = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        column.set_size_request(320, -1)

        # Slot for add_header_widget, above the RecipeToolbar.
        self._header_slot = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self._header_slot.set_hexpand(True)
        column.append(self._header_slot)

        self._toolbar.set_hexpand(True)
        column.append(self._toolbar)

        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_vexpand(True)
        scroll.set_child(self._panel)
        column.append(scroll)

        self._status_label = Gtk.Label()
        self._status_label.set_halign(Gtk.Align.START)
        self._status_label.set_wrap(True)
        self._status_label.add_css_class("dim-label")
        column.append(self._status_label)

        buttons = ToolbarRow()  # a second line when the column is narrow

        self._undo_button = Gtk.Button(icon_name="edit-undo-symbolic")
        self._undo_button.set_tooltip_text(UNDO_TOOLTIP)
        set_accessible_label(self._undo_button, UNDO_TOOLTIP)
        self._undo_button.connect("clicked", lambda _b: self.undo())
        buttons.append(self._undo_button)

        self._redo_button = Gtk.Button(icon_name="edit-redo-symbolic")
        self._redo_button.set_tooltip_text(REDO_TOOLTIP)
        set_accessible_label(self._redo_button, REDO_TOOLTIP)
        self._redo_button.connect("clicked", lambda _b: self.redo())
        buttons.append(self._redo_button)

        self._save_button = Gtk.Button(label=SAVE_LABEL)
        self._save_button.add_css_class("suggested-action")
        self._save_button.connect("clicked", self._on_save_clicked)
        set_accessible_label(self._save_button, SAVE_LABEL)
        buttons.append(self._save_button)

        self._apply_all_button = Gtk.Button(label=APPLY_ALL_LABEL)
        self._apply_all_button.connect("clicked", self._on_apply_all_clicked)
        set_accessible_label(self._apply_all_button, APPLY_ALL_LABEL)
        buttons.append(self._apply_all_button)

        self._stop_button = Gtk.Button(label=STOP_LABEL)
        self._stop_button.add_css_class("destructive-action")
        self._stop_button.connect("clicked", self._on_stop_clicked)
        set_accessible_label(self._stop_button, STOP_LABEL)
        self._stop_button.set_visible(False)
        buttons.append(self._stop_button)

        column.append(buttons)
        # At most 520 px wide; the picture gets the rest (issue #406).
        return settings_column(column)

    # --- documents -------------------------------------------------------

    def open_files(self, paths) -> int:
        """Open files in the pane; return how many were added.

        Registered openers see every path first (folders and non-TIFFs
        included); what none claims falls back to the TIFF file target.
        Unreadable files are skipped, and one banner names them all. The
        first NEW file is selected. A file already open is left alone,
        unless its picture did not load: then it is tried again.
        """
        added = 0
        first_new = None
        first_retry = None
        self._banner.clear(OPEN_ACTION)  # a new try: its last error is over
        self._open_failures = []
        try:
            for path in paths:
                item = Path(path)
                key = str(item)
                if key in self._docs:
                    if self._docs[key]["load_failed"] and first_retry is None:
                        first_retry = key
                    continue
                target = self._claim_target(item)
                if target is None:
                    continue
                if target.note:
                    kit.show_toast(self, target.note)
                self._docs[key] = {
                    "target": target,
                    "recipe": target.recipe,
                    "history": RecipeHistory(target.recipe),
                    "base": None,
                    "render_base": None,
                    "dpi": _DEFAULT_DPI,
                    # adjust.histogram of "base", counted off the GTK thread
                    # once per file and kept for every later switch (#352).
                    "histogram": None,
                    # True once reading its picture failed: opening the file
                    # again then tries again instead of doing nothing.
                    "load_failed": False,
                }
                self._order.append(key)
                self._add_file_row(target.label or item.name, key)
                added += 1
                if first_new is None:
                    first_new = key
        finally:
            self._show_open_failures()
        if added:
            self._stack.set_visible_child_name("editor")
            self._select_path(first_new)
        elif first_retry is not None:
            self._retry_load(first_retry)
        return added

    def _show_open_failures(self):
        """One banner for every file this open could not read (#255)."""
        failures, self._open_failures = self._open_failures, None
        if not failures:
            return
        if len(failures) == 1:
            [(_name, problem, next_step)] = failures
            self._banner.show(problem, next_step, action=OPEN_ACTION)
            return
        self._banner.show(
            OPEN_SEVERAL_FAILED_TEXT.format(
                count=len(failures),
                names=kit.list_names([name for name, _problem, _step in failures]),
            ),
            OPEN_SEVERAL_FAILED_NEXT_STEP,
            action=OPEN_ACTION,
            details="\n".join(problem for _name, problem, _step in failures),
        )

    def _retry_load(self, key):
        """Read the picture of a listed file again, its settings kept."""
        if key == self._current:
            self._start_load(key)
        else:
            self._select_path(key)

    def _claim_target(self, item):
        """The EditTarget for one path, or None when nothing claims it.

        Registered openers run in registration order on every path;
        only what none of them accepts falls through to the TIFF file
        target. An opener that raises ValueError reports the failure as
        ``Could not open {file}: {message}`` and the path is skipped.
        """
        self._opening_name = item.name
        for opener, _patterns, _filter_name in self._openers:
            try:
                target = opener(item)
            except ValueError as exc:
                self._open_failed(item.name, exc)
                return None
            if target is not None:
                return target
        if item.suffix.lower() not in _TIFF_SUFFIXES:
            return None
        try:
            return edit_io.file_target(item)
        except (OSError, ValueError) as exc:
            self._open_failed(item.name, exc)
            return None

    def choose_files(self):
        """Ask for files to open, as ``Open Files…`` does (Ctrl+O; issue #257)."""
        self._on_open_files_clicked(None)

    def _on_open_files_clicked(self, _button):
        """``Open Files…`` — one ``TIFF scans`` filter plus one filter per
        registered opener (issue #75), through the kit's file dialog
        (issue #255).
        """
        filters = [kit.file_filter("TIFF scans", "*.tiff", "*.tif")]
        filters.extend(
            kit.file_filter(filter_name, *patterns)
            for _opener, patterns, filter_name in self._openers
        )
        kit.choose_files(
            self,
            kit.OPEN_MULTIPLE,
            OPEN_FILES_LABEL,
            self._on_open_files_chosen,
            filters=filters,
        )

    def _on_open_files_chosen(self, files):
        """The file dialog's answer: open every local file chosen."""
        self.open_files([file.get_path() for file in files if file.get_path()])

    def _add_file_row(self, name, key):
        row = Gtk.ListBoxRow()
        label = Gtk.Label(label=name, halign=Gtk.Align.START)
        # A long name goes on to more lines, between words or letters,
        # instead of widening the file column (issue #406). The row's
        # tooltip still shows the whole path.
        label.set_wrap(True)
        label.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        label.set_xalign(0.0)
        label.set_margin_top(4)
        label.set_margin_bottom(4)
        label.set_margin_start(6)
        row.set_child(label)
        row.set_tooltip_text(key)
        self._file_list.append(row)
        self._rows[key] = row

    def _on_row_selected(self, _list_box, row):
        if row is None:
            return
        for key, candidate in self._rows.items():
            if candidate is row:
                self._select_path(key)
                break

    def _select_path(self, path):
        """Switch to one open file, keeping the previous file's state."""
        if path == self._current:
            return
        self._flush_pending_edit()
        self._current = path
        doc = self._docs.get(path)
        if doc is not None:
            self._apply_recipe(doc["recipe"])
            row = self._rows.get(path)
            if row is not None and row.get_parent() is not None:
                self._file_list.select_row(row)
            self._update_undo_buttons()
            if doc["base"] is None:
                # No picture, adjusted preview or histogram from the
                # previous file while this one loads (issue #203).
                self._live.cancel()
                self._canvas.clear_preview()
                self._proxy_overlay = None
                self._panel.set_source_image(None)
                self._panel.set_single_band(False)
                self._start_load(path)
            else:
                self._show_base(doc)
                self._request_render()
        self._emit_current_changed()

    def get_current_path(self) -> "str | None":
        return self._current

    def get_current_recipe(self):
        """The current file's recipe (fresh from the panel), or None."""
        doc = self._current_doc()
        if doc is None:
            return None
        recipe = self._get_panel_recipe()
        doc["recipe"] = recipe
        return recipe

    def _current_doc(self):
        return self._docs.get(self._current) if self._current is not None else None

    def _get_panel_recipe(self):
        """The panel's recipe; the doc's copy if the panel cannot build one."""
        doc = self._current_doc()
        try:
            return self._panel.get_recipe()
        except ValueError:
            return doc["recipe"] if doc is not None else None

    # --- extension API (issue #75) ---------------------------------------

    @property
    def settings(self):
        """The Settings object the page was built with, or None."""
        return self._settings

    @property
    def canvas(self):
        """The PreviewCanvas (preview px == full-res base px)."""
        return self._canvas

    def get_current_base(self) -> "Image | None":
        """The current file's decoded base image, or None while it loads."""
        doc = self._current_doc()
        return doc["base"] if doc is not None else None

    def commit_recipe(self, recipe) -> bool:
        """Commit ``recipe`` as ONE undoable settings step; False with no file.

        The public form of a paste or preset landing on the pane:
        pending edit flushed, one history push, the panel updated under
        the changed-signal guard, then one live render.
        """
        doc = self._current_doc()
        if doc is None:
            return False
        self._flush_pending_edit()
        doc["recipe"] = recipe
        doc["history"].push(recipe)
        self._apply_recipe(recipe)
        self._update_undo_buttons()
        self._request_render()
        return True

    def focus_tool(self, op_id) -> bool:
        """Focus the adjustment tool for ``op_id``; False when it has none."""
        return bool(self._panel.focus_tool(op_id))

    def apply_local_contrast_check(self, available):
        """Pass the startup check's answer to the panel (issue #180)."""
        self._panel.apply_local_contrast_check(available)

    def add_canvas_tool(self, widget):
        """Append ``widget`` to the canvas toolbar, after the view toggles."""
        self._canvas_toolbar.append(widget)

    def add_header_widget(self, widget):
        """Append ``widget`` to the slot above the RecipeToolbar."""
        self._header_slot.append(widget)

    def register_opener(self, opener, patterns, filter_name):
        """Register ``opener(path) -> EditTarget | None`` for documents.

        Openers run in registration order on every path opened (folders
        and non-TIFFs included) before the TIFF fallback. ``patterns``
        (glob strings like ``"*.raw"``) and ``filter_name`` add one
        filter to the ``Open Files…`` dialog. An opener that raises
        ValueError reports ``Could not open {file}: {message}`` and the
        path is skipped.
        """
        self._openers.append((opener, tuple(patterns), str(filter_name)))

    def add_current_changed_callback(self, fn):
        """Call ``fn(path_or_None)`` after every file switch (or close)."""
        self._current_changed.append(fn)

    def add_render_callback(self, fn):
        """Call ``fn(image_or_None)`` with every live render result (issue #81).

        ``image`` is the undecorated render of the current file's recipe
        at preview size (no clipping overlay). None means there is no
        render to show: the recipe has no ops (so the file shows as it
        is) or the live preview failed. Every settings change, undo,
        redo and file switch ends in one of these calls.
        """
        self._render_callbacks.append(fn)

    def _emit_render(self, image):
        for fn in list(self._render_callbacks):
            fn(image)

    def _emit_current_changed(self):
        for fn in list(self._current_changed):
            fn(self._current)

    def _load_extensions(self):
        """Let each installed extension module attach to the page.

        A module that is not installed is skipped and nothing else is
        ignored. An exception raised inside ``attach_to_edit_page`` is
        printed to stderr and the page keeps working.
        """
        for name in EXTENSION_MODULES:
            try:
                module = importlib.import_module(name)
            except ModuleNotFoundError as exc:
                if exc.name == name:
                    continue
                raise
            attach = getattr(module, "attach_to_edit_page", None)
            if attach is None:
                continue
            try:
                attach(self)
            except Exception:
                traceback.print_exc()

    # --- history (undo / redo) ------------------------------------------

    def undo(self) -> bool:
        """Undo the last settings change; False when there is none."""
        self._flush_pending_edit()
        doc = self._current_doc()
        if doc is None:
            return False
        recipe = doc["history"].undo()
        if recipe is None:
            return False
        self._after_history_move(doc, recipe)
        return True

    def redo(self) -> bool:
        """Redo the settings change an undo left; False when there is none."""
        self._flush_pending_edit()
        doc = self._current_doc()
        if doc is None:
            return False
        recipe = doc["history"].redo()
        if recipe is None:
            return False
        self._after_history_move(doc, recipe)
        return True

    def _after_history_move(self, doc, recipe):
        doc["recipe"] = recipe
        self._apply_recipe(recipe)
        self._update_undo_buttons()
        self._request_render()

    def _update_undo_buttons(self):
        doc = self._current_doc()
        can_undo = bool(doc and doc["history"].can_undo)
        can_redo = bool(doc and doc["history"].can_redo)
        self._undo_button.set_sensitive(can_undo)
        self._redo_button.set_sensitive(can_redo)

    # --- live preview + history push (the #73 debounce pattern) ----------

    def _on_panel_changed(self, _panel):
        doc = self._current_doc()
        if doc is None:
            return
        doc["recipe"] = self._get_panel_recipe()
        if self._applying:
            # A set-recipe echo (undo/redo/switch/paste): re-render but
            # never push — without this guard an undo would push a new
            # state and clear redo.
            self._request_render()
            return
        self._arm_edit_timer()

    def _arm_edit_timer(self):
        if self._edit_timer is not None:
            GLib.source_remove(self._edit_timer)
        self._edit_timer = GLib.timeout_add(EDIT_DEBOUNCE_MS, self._on_edit_timer)

    def _on_edit_timer(self):
        """The debounced edit lands here: ONE history push + one render."""
        self._edit_timer = None
        doc = self._current_doc()
        if doc is None:
            return False
        recipe = self._get_panel_recipe()
        doc["recipe"] = recipe
        doc["history"].push(recipe)  # coalesces a slider drag into one step
        self._update_undo_buttons()
        self._request_render()
        return False

    def _flush_pending_edit(self):
        """Push any debounced edit now, before the state is left behind.

        With no edit pending nothing is pushed and the file's recipe is
        left exactly as it was opened or committed, so opening,
        switching files, painting a stroke or saving never records a
        history step on its own (issue #202).
        """
        if self._edit_timer is None:
            return
        GLib.source_remove(self._edit_timer)
        self._edit_timer = None
        doc = self._current_doc()
        if doc is None:
            return
        recipe = self._get_panel_recipe()
        doc["recipe"] = recipe
        doc["history"].push(recipe)
        self._update_undo_buttons()

    def _apply_recipe(self, recipe):
        """Show ``recipe`` in the panel under the changed-signal guard."""
        self._applying = True
        try:
            self._panel.set_recipe(recipe)
        except ValueError as exc:
            kit.show_toast(self, str(exc))
        finally:
            self._applying = False

    def _on_settings_applied(self, recipe):
        """A paste or preset from the toolbar: one undoable settings step."""
        self.commit_recipe(recipe)

    def _request_render(self):
        doc = self._current_doc()
        if doc is None or doc["base"] is None:
            self._live.cancel()
            self._proxy_overlay = None
            self._canvas.clear_overlay()
            self._update_full_view()
            return
        # A grey file renders as "L", exactly as its saved file does
        # (studio.render); the RGB base is for display only (PR #153 probe).
        render_base = doc.get("render_base") or doc["base"]
        recipe = self._get_panel_recipe()
        # The affected-area mask or clipping marks are drawn by the worker
        # with the render, never on the GTK thread (issue #295).
        self._live.request(render_base, recipe, view=self._panel.live_view(recipe))
        self._update_full_view()

    def _on_live_result(self, image, shown=None):
        doc = self._current_doc()
        if image is None or doc is None or doc["base"] is None:
            self._proxy_overlay = None
            self._canvas.clear_overlay()
            self._emit_render(None)
            return
        width, height = doc["base"].size
        # The render stays ``image`` and the worker's drawing ``shown``, in
        # that order: the engine notes read the render (issue #295 review).
        shown = self._panel.decorate_live_result(image, shown)
        self._proxy_overlay = (pil_to_texture(shown), (0, 0, width, height))
        if not self._full_view_current():
            self._canvas.set_overlay(*self._proxy_overlay)
        self._emit_render(image)

    # --- the full-resolution view at pixel size (issue #98) ---------------

    def _full_view_key(self):
        """``(path, recipe JSON, Show clipping)`` when the full view applies now, else None.

        It applies at :data:`FULL_RES_MIN_ZOOM` or closer, for a file
        larger than the live-preview copy, with at least one op set. It
        steps aside while Selective colour's ``Show affected area`` is on,
        so the mask view (drawn on the live copy) is never covered.
        """
        doc = self._current_doc()
        if doc is None or doc["base"] is None:
            return None
        if self._panel.show_affected_area():
            return None
        zoom = self._canvas.get_zoom()
        if zoom is None or zoom < FULL_RES_MIN_ZOOM:
            return None
        from .. import render

        if max(doc["base"].size) <= render.PROXY_MAX_EDGE:
            return None
        recipe = self._get_panel_recipe()
        if not recipe.ops:
            return None
        return (
            self._current,
            json.dumps(recipe.to_dict(), sort_keys=True),
            self._panel.show_clipping(),
        )

    def _full_view_current(self):
        """True when the overlay shows a full render of what the pane shows now."""
        key = self._full_view_key()
        return key is not None and self._full_shown is not None and self._full_shown[0] == key

    def _update_full_view(self):
        """Start, reuse or drop the full-resolution render for the current view."""
        key = self._full_view_key()
        if key is None:
            self._full_live.cancel()
            self._full_pending = None
            self._full_res_label.set_visible(False)
            if self._proxy_overlay is not None:
                self._canvas.set_overlay(*self._proxy_overlay)
            return
        if self._full_shown is not None and self._full_shown[0] == key:
            # A newer render still running (an undo before it ended) would
            # replace the remembered picture when it lands, and the next
            # live-preview result would then cover this one under the
            # "Full resolution" label (Luz, PR #307 review): drop it.
            self._full_live.cancel()
            self._full_pending = None
            width, height = self._current_doc()["base"].size
            self._canvas.set_overlay(self._full_shown[1], (0, 0, width, height))
            self._set_full_label(FULL_RES_SHOWN_TEXT)
            return
        if self._full_pending == key:
            return
        self._full_pending = key
        self._full_clipping = key[2]
        self._set_full_label(FULL_RES_RENDERING_TEXT)
        # A grey file renders as "L", exactly as its saved file and the
        # live preview do (see :meth:`_request_render`).
        doc = self._current_doc()
        render_base = doc.get("render_base") or doc["base"]
        self._full_live.request(render_base, self._get_panel_recipe())

    def _render_full_view(self, image, recipe):
        """The full view's render, on the worker thread, with Show clipping as requested.

        :meth:`_update_full_view` records the toggle on the GTK thread just
        before each request. A later request may overwrite it while an
        earlier render runs, but that earlier result is stale and the
        controller drops it, so a shown render always used its own
        request's setting.
        """
        return _render_full(image, recipe, show_clipping=self._full_clipping)

    def _start_full_render(self, work):
        """The full view's ``start_worker``: one full-size render at a time.

        Every settings change at pixel size asks for a new full-size
        render. Each used to start at once while the older ones, already
        stale, kept running: five side by side froze the window for 5.9 s
        on a 4500 × 3000 picture (Luz, PR #307 review). Now a render asked
        for while one runs waits, replacing any older one waiting, and
        starts when the running one ends, unless a newer request or a
        cancel has made it stale by then. This runs on the GTK thread
        (the controller's timer, or :meth:`_on_full_render_ended`), so
        ``_full_running`` and ``_full_waiting`` need no lock.
        """
        if self._full_running:
            self._full_waiting = (self._full_live.generation, work)
            return
        self._full_running = True

        def run():
            try:
                work()
            finally:
                GLib.idle_add(self._on_full_render_ended)

        threading.Thread(target=run, daemon=True).start()

    def _on_full_render_ended(self):
        """GTK thread: a full-size render ended; start the newest one waiting."""
        self._full_running = False
        waiting, self._full_waiting = self._full_waiting, None
        if waiting is not None and waiting[0] == self._full_live.generation:
            self._start_full_render(waiting[1])
        return False

    def _set_full_label(self, text):
        self._full_res_label.set_label(text)
        self._full_res_label.set_visible(True)

    def _on_zoom_changed(self):
        self._update_full_view()
        return False

    def _on_full_result(self, image):
        key, self._full_pending = self._full_pending, None
        doc = self._current_doc()
        if image is None or key is None or doc is None or doc["base"] is None:
            return
        # The worker already marked the clipped pixels when this key had
        # Show clipping on, so the GTK thread only makes the texture. The
        # engine notes are set here, on the GTK thread, from the engines
        # this render recorded: passing the result as its own ``shown``
        # means nothing is drawn here.
        self._panel.decorate_live_result(image, image)
        self._full_shown = (key, pil_to_texture(image))
        if self._full_view_key() == key:
            width, height = doc["base"].size
            self._canvas.set_overlay(self._full_shown[1], (0, 0, width, height))
            self._set_full_label(FULL_RES_SHOWN_TEXT)

    def _on_full_error(self, message):
        self._full_pending = None
        self._full_res_label.set_visible(False)
        self._set_status(FULL_RES_FAILED_TEXT.format(message=message))

    def _on_live_error(self, message):
        self._proxy_overlay = None
        self._canvas.clear_overlay()
        self._set_status(LIVE_PREVIEW_FAILED.format(message=message))
        self._emit_render(None)

    # --- base image loading (never in a GTK callback) --------------------

    def _start_load(self, path):
        self._load_generation += 1
        generation = self._load_generation
        self._banner.clear(_load_action(path))  # a new try for this file
        doc = self._docs.get(path)
        image_path = doc["target"].image_path if doc is not None else path

        def work():
            try:
                with Image.open(image_path) as handle:
                    dpi = _dpi_pair(handle.info)
                    # A single-band "L" file renders as one grey channel
                    # (studio.render), so the live render gets that grey
                    # image too; the canvas and histograms show RGB.
                    # A 16-bit grey file is scaled to 8-bit first, never
                    # clipped to white (#196), and is single-band too.
                    eight_bit = narrow_to_8bit(handle)
                    single_band = eight_bit.mode == "L"
                    base = eight_bit.convert("RGB")
                    render_base = eight_bit.convert("L") if single_band else base
            except Exception as exc:
                GLib.idle_add(
                    self._on_load_done, generation, path, None, None, str(exc)
                )
                return
            GLib.idle_add(
                self._on_load_done,
                generation,
                path,
                base,
                dpi,
                None,
                single_band,
                render_base,
            )

        threading.Thread(target=work, daemon=True).start()

    def _on_load_done(
        self, generation, path, base, dpi, error, single_band=False, render_base=None
    ):
        if generation != self._load_generation:
            return False
        doc = self._docs.get(path)
        if doc is None or self._current != path:
            return False
        if error is not None:
            # A file that cannot be read leaves the picture area empty,
            # never showing another file's picture (issue #203).
            self._live.cancel()
            self._canvas.clear_preview()
            self._proxy_overlay = None
            doc["load_failed"] = True
            self._banner.show(
                OPEN_FAILED_TEXT.format(file=Path(path).name, message=error),
                OPEN_FAILED_NEXT_STEP,
                action=_load_action(path),
            )
            return False
        doc["load_failed"] = False
        doc["base"] = base
        doc["render_base"] = render_base if render_base is not None else base
        doc["dpi"] = dpi
        doc["single_band"] = bool(single_band)
        self._show_base(doc)
        self._request_render()
        self._start_histogram(path, doc)
        return False

    def _show_base(self, doc):
        base = doc["base"]
        if base is None:
            return
        # set_preview clears the overlay; never put the previous file's
        # adjusted copy back over this one (issue #203).
        self._proxy_overlay = None
        self._canvas.set_preview(pil_to_texture(base), base.size, doc["dpi"])
        self._canvas.set_compare_mode(self._active_view_mode())
        # The Levels/Curves histograms show this file; a grey file locks
        # the per-channel controls (issue #78 review). Their counts come
        # from _start_histogram's worker: until then they stay empty (#352).
        self._panel.set_source_image(base, histogram=doc.get("histogram"))
        self._panel.set_single_band(doc.get("single_band", False))
        # set_preview cleared the pins; the loaded base can carry them.
        self._pipettes.refresh_markers()

    def _start_histogram(self, path, doc):
        """Count the loaded file's Levels/Curves histogram on a worker (issue #352).

        ``adjust.histogram`` walks every pixel of the full-size file in
        Python. Levels and Curves each did that on the GTK thread, which
        froze the window for 1 to 6 s on a large scan every time a file
        opened or was clicked back to. Now it runs here, once per loaded
        file, and :meth:`_on_histogram_done` keeps the counts with it.
        """
        base = doc["base"]

        def work():
            try:
                histogram = adjust.histogram(base)
            except Exception:
                traceback.print_exc()  # the histograms stay empty
                return
            GLib.idle_add(self._on_histogram_done, path, doc, base, histogram)

        threading.Thread(target=work, daemon=True).start()

    def _on_histogram_done(self, path, doc, base, histogram):
        """GTK thread: keep the counts with their file; show them if it is shown.

        Counts are kept only for the picture they were made from. While
        another file is shown they are never put on it: they wait with
        their own file and appear at once when it is clicked back to.
        """
        if self._docs.get(path) is not doc or doc["base"] is not base:
            return False
        doc["histogram"] = histogram
        if self._current == path:
            self._panel.set_source_histogram(histogram)
        return False

    def _pipette_box(self):
        """Where the current base sits on the canvas: all of it (issue #80)."""
        base = self.get_current_base()
        if base is None:
            return None
        return (0, 0, base.size[0], base.size[1])

    def _active_view_mode(self):
        if self._view_buttons["before"].get_active():
            return "before"
        return "after"

    # --- canvas controls -------------------------------------------------

    def _on_zoom_fit(self, _button):
        self._canvas.zoom_fit()

    def _on_zoom_100(self, _button):
        self._canvas.zoom_100()

    def _on_zoom_in(self, _button):
        self._canvas.zoom_in()

    def _on_zoom_out(self, _button):
        self._canvas.zoom_out()

    def _on_view_toggled(self, button, mode):
        if button.get_active():
            self._canvas.set_compare_mode(mode)

    # --- saving ----------------------------------------------------------

    def _on_save_clicked(self, _button):
        self.save_current()

    def save_current(self, run_sync=False) -> dict:
        """Save the current recipe as a NEW ``<stem>_edited.tiff`` + sidecar.

        With ``run_sync=True`` everything runs inline and the
        ``edit_io.save_target`` result dict is returned (tests use this);
        otherwise the save runs on a worker thread and ``{}`` is
        returned — the result lands as a toast.
        """
        self._flush_pending_edit()
        doc = self._current_doc()
        if doc is None:
            return {
                "ok": False,
                "render": None,
                "sidecar": None,
                "backup": None,
                "message": NO_FILE_TEXT,
            }
        recipe = doc["recipe"]
        self._banner.clear(SAVE_ACTION)  # a new try: its last error is over

        def run():
            result = edit_io.save_target(doc["target"], recipe)
            if run_sync:
                self._finish_save(result)
                return result
            GLib.idle_add(self._finish_save, result)
            return None

        if run_sync:
            return run()
        threading.Thread(target=run, daemon=True).start()
        return {}

    def _finish_save(self, result):
        if result.get("ok"):
            render = result.get("render") or ""
            render_name = Path(render).name if render else ""
            message = result.get("message") or ""
            text = SAVE_OK_NOTE_TEXT if message else SAVE_OK_TEXT
            kit.show_toast(self, text.format(render_name=render_name, message=message))
        else:
            self._banner.show(
                SAVE_FAIL_TEXT.format(message=result.get("message", "")),
                SAVE_FAILED_NEXT_STEP,
                action=SAVE_ACTION,
            )
        return False

    def show_error(self, problem, next_step):
        """Report a file that could not be opened, with the next step (#255).

        An opener (``register_opener``) calls this for a file it
        recognised but cannot open, e.g. a raw archive that fails its
        checksum check. While several files open, the failures are
        collected and one banner names them all.
        """
        if self._open_failures is not None:
            self._open_failures.append((self._opening_name, problem, next_step))
        else:
            self._banner.show(problem, next_step, action=OPEN_ACTION)

    def _open_failed(self, name, reason):
        """A file could not be opened: say so with the next step (#255)."""
        self.show_error(
            OPEN_FAILED_TEXT.format(file=name, message=reason), OPEN_FAILED_NEXT_STEP
        )

    # --- batch (Apply Preset to All Files…) ------------------------------

    def _on_apply_all_clicked(self, _button):
        try:
            entries = presets.list_preset_entries(self._presets_dir)
        except (ValueError, OSError):
            entries = []
        names = [entry["name"] for entry in entries]
        # Each entry acts on its own file, even when two share a name (#304).
        files = [entry["file"] for entry in entries]
        if not names:
            self._set_status(NO_PRESETS_TEXT)
            return
        dialog = Adw.AlertDialog(heading=BATCH_DIALOG_HEADING)
        # A preset saved by a newer version is listed with its mark (#304).
        dropdown = Gtk.DropDown.new_from_strings(
            [presets.preset_label(entry) for entry in entries]
        )
        dialog.set_extra_child(dropdown)
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("apply", APPLY_LABEL)
        dialog.set_response_appearance("apply", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response("apply")
        dialog.set_close_response("cancel")
        dialog.connect("response", self._on_apply_all_response, dropdown, names, files)
        root = self.get_root()
        if root is not None:
            dialog.present(root)

    def _on_apply_all_response(self, dialog, response, dropdown, names, files=None):
        try:
            if response == "apply":
                index = dropdown.get_selected()
                if 0 <= index < len(names):
                    file = files[index] if files is not None else None
                    self.apply_preset_to_all(names[index], file=file)
        finally:
            if dialog.get_root() is not None:
                dialog.close()

    def apply_preset_to_all(self, name, run_sync=False, file=None) -> list:
        """Merge the preset into every open file's settings and save.

        Runs ``edit_io.apply_preset_to_files`` over every open file with
        ``stop_check`` wired to the ``Stop`` button (an honest stop:
        between files). The preset is merged into the settings the pane
        holds for each file, unsaved changes included, not into its last
        saved settings (issue #197). Documents whose target kind is not
        ``"file"`` (archives) are skipped and counted in the status. With
        ``run_sync=True`` it runs inline and returns the result list
        (tests use this); otherwise it runs on a worker thread and ``[]``
        is returned. Open documents get the same merge applied to their
        session recipe (one undoable step each), so the pane and the
        sidecar never disagree. ``file`` is the chosen entry's own preset
        file (issue #304).
        """
        self._flush_pending_edit()
        try:
            ops = presets.load_preset(self._presets_dir, name, file=file)["ops"]
        except (ValueError, OSError) as exc:
            self._set_status(str(exc))
            return []
        paths = [
            key for key in self._order
            if self._docs[key]["target"].kind == "file"
        ]
        # Snapshot on the main thread: what each file shows right now.
        recipes = {key: self._docs[key]["recipe"] for key in paths}
        skipped = len(self._order) - len(paths)
        total = len(paths)
        if not self._order:
            self._set_status(NO_FILE_TEXT)
            return []
        self._stop_requested = False
        self._batch_running = True
        self._update_batch_controls()
        self._show_batch_progress(kit.FILES_SAVED.running(0, total))
        landed = {"ok": 0, "failed": 0}

        def progress(_index, _total, result):
            # The shared sentence with the running counts (issue #401).
            landed["ok" if result.get("ok") else "failed"] += 1
            GLib.idle_add(
                self._show_batch_progress,
                kit.FILES_SAVED.running(landed["ok"], total, landed["failed"]),
            )

        def run():
            results = edit_io.apply_preset_to_files(
                paths, ops, stop_check=lambda: self._stop_requested,
                progress=progress, recipes=recipes,
            )
            if run_sync:
                self._finish_batch(results, total, ops, skipped)
                return results
            GLib.idle_add(self._finish_batch, results, total, ops, skipped)
            return None

        if run_sync:
            return run()
        threading.Thread(target=run, daemon=True).start()
        return []

    def _finish_batch(self, results, total, ops, skipped=0):
        """The batch ended: the Queue's Apply Preset sentence (issue #401)."""
        ok = sum(1 for item in results if item.get("ok"))
        failed = len(results) - ok
        if self._stop_requested and len(results) < total:
            text = kit.FILES_SAVED.stopped(ok, total, failed)
        else:
            text = kit.FILES_SAVED.finished(ok, total, failed)
        notes = BATCH_SKIPPED_TEXT.format(skipped=skipped) if skipped else ""
        # Settings files this version could not read were kept (#144).
        notes += edit_io.batch_kept_part(results)
        self._set_status(kit.FILES_SAVED.add_notes(text, notes))
        self._batch_running = False
        kit.report_activity(self, BATCH_ACTIVITY, kit.ACTIVITY_WORK, "", False)
        self._stop_requested = False
        self._update_batch_controls()
        # The pane follows the sidecars (one undoable step per document).
        done = {item.get("path") for item in results if item.get("ok")}
        for key, doc in self._docs.items():
            if key not in done:
                continue
            # The same merge the sidecars got (issue #165): strokes stay put.
            merged = merge_transferable_ops(doc["recipe"], ops)
            doc["recipe"] = merged
            doc["history"].push(merged)
            if key == self._current:
                self._apply_recipe(merged)
        self._update_undo_buttons()
        self._request_render()
        return False

    def _on_stop_clicked(self, _button):
        self._stop_requested = True

    def _show_batch_progress(self, text):
        """Show the batch's sentence here and on the status bar (issue #257).

        While the batch runs the status bar's jobs line shows the same
        sentence; a count that lands after the batch ended changes only
        this pane's line.
        """
        self._set_status(text)
        kit.report_activity(
            self, BATCH_ACTIVITY, kit.ACTIVITY_WORK, text, self._batch_running
        )
        return False

    def _update_batch_controls(self):
        self._stop_button.set_visible(self._batch_running)
        self._save_button.set_sensitive(not self._batch_running)
        self._apply_all_button.set_sensitive(not self._batch_running)

    # --- small helpers ---------------------------------------------------

    def _set_status(self, message):
        self._status_label.set_text(str(message))
