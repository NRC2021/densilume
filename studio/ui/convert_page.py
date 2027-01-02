"""Convert pane — run selectable converter adapters on a scan.

Shows available adapters with checkboxes, an input file selector,
and a convert button that runs the selected adapters one after
another on a background thread, collecting results and stats. One at
a time is what makes Escape honest: it stops between converters, and
"Done" waits for every converter that started (issue #211).

A "Frames" group (issue #5) splits a multi-frame strip scan into
individual frames: detection lists one row per frame, checkboxes
pick the frames to convert, and the frames button runs a nested
batch — every checked frame × every selected adapter, one item at
a time so Escape stops it honestly between conversions.
"""

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

import os
import threading
from pathlib import Path

from gi.repository import Adw, Gtk, GLib

from .. import recipe
from ..adapters import get_all_adapters, new_output_dir
from ..adapters.recovery import run_with_recovery
from ..framedetect import claim_frame_path, detect_frames, extract_frame
from . import kit
from .a11y import set_accessible_label
from .recovery_options import make_recovery_group

#: The Convert pane's sentences (issue #255): Convert counts converters,
#: Convert Selected Frames counts conversions (frame × converter), and
#: its first step counts the frames cut out of the scan.
CONVERTERS_FINISHED = kit.CONVERTERS_FINISHED
CONVERSIONS_FINISHED = kit.CONVERSIONS_FINISHED
FRAMES_EXTRACTED = kit.ProgressWording(
    "{done} of {total} frames extracted",
    "{done} of {total} frame extracted",
    running_item="frame",
)

#: The next step each error banner gives (issue #255).
CONVERSION_FAILED_NEXT_STEP = (
    "The Results list below says why and what to try; then convert again."
)
FOLDER_FAILED_NEXT_STEP = (
    "Move the scan to a folder you can write to, or fix that folder's "
    "permissions, then try again."
)
FRAMES_FAILED_NEXT_STEP = (
    "The rows under Results say why; check that the scan's folder can be "
    "written, then try again."
)
RETRY_NEXT_STEP = "Try again; if it keeps failing, restart Lumenosity."

#: The actions whose errors the banner keeps apart.
CONVERT_ACTION = "convert"
FRAMES_ACTION = "frames"
#: The pane's run on the main window's status bar (#257): a Convert run
#: or a frame batch (cutting out frames, then converting them); the two
#: never run at once.
RUN_ACTIVITY = "convert pane"


def _failed_problem(names, things):
    """The banner's problem sentence: ``darktable failed`` or ``2 converters
    failed: darktable, minilab`` (``things`` is the plural counted).
    A long list names the first few and counts the rest."""
    if len(names) == 1:
        return f"{names[0]} failed"
    return f"{len(names)} {things} failed: {kit.list_names(names)}"


def _not_extracted_problem(names):
    """The banner's sentence for frames that were not cut out of the scan."""
    if len(names) == 1:
        return f"{names[0]} could not be cut out of the scan"
    return (
        f"{len(names)} frames could not be cut out of the scan: "
        f"{kit.list_names(names)}"
    )


def _frame_counts(batch):
    """``(done, total, failed)`` conversions of a frames batch, the ones
    lost with a frame that was not cut out included."""
    missed = batch["missed"]
    return batch["succeeded"], batch["total"] + missed, len(batch["failed"]) + missed


class ConvertPage(Gtk.Box):
    """Convert pane with adapter selection and batch execution."""

    #: Resting subtitle of the "Detect frames" row (issue #5).
    _DETECT_SUBTITLE = "Split a multi-frame strip scan into individual frames"

    def __init__(self, settings=None, **kwargs):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=16, **kwargs)

        self._settings = settings
        self._loading = False  # suppress save-on-restore
        self._adapters = {}
        self._adapter_rows = {}
        self._results = {}
        self._input_path = None
        self._results_input_path = None  # the file _results came from (#206)
        self._converting = False
        self._stop_requested = False  # Escape sets this (issue #8)
        self._convert_batch = None  # state dict while a Convert run goes (#211)

        # Frames state (issue #5)
        self._frames_rows = []  # [{"row", "check", "box", "number"}] per frame
        self._frame_batch = None  # state dict while a frames batch runs
        self._frames_group = None
        self._detect_row = None
        self._frames_header_row = None
        self._frames_counter = None
        self._frames_convert_button = None
        self._result_rows = []  # rows added to the Results group

        self._build_ui()
        self._build_detect_row()  # initial Frames group content (issue #5)
        self._populate_adapters()

    def _build_ui(self):
        # --- Header ---
        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        title_icon = Gtk.Image.new_from_icon_name("preferences-color-symbolic")
        title_icon.add_css_class("page-title-icon")
        title_icon.set_pixel_size(24)
        header.append(title_icon)
        title = Gtk.Label(label="Convert")
        title.add_css_class("page-title")
        title.set_halign(Gtk.Align.START)
        header.append(title)

        # --- Errors (issue #255): top of the pane, under the header ---
        self._banner = kit.ErrorBanner(pane="Convert")
        kit.add_pane_heading(self, header, self._banner)

        # --- Everything below the heading scrolls (issue #407) ---
        body = kit.create_pane_body()
        self.append(body)

        # --- Input file ---
        input_frame = Adw.PreferencesGroup(
            title="Input Scan",
            description=(
                "The scan to convert — the file itself is only ever "
                "read, never modified."
            ),
        )
        body.append(input_frame)

        self._input_row = kit.plain_row(
            title="No file selected",
            subtitle="Click to choose a TIFF scan, or scan one in Capture first",
        )
        self._input_row.set_activatable(True)
        self._input_row.set_tooltip_text("Choose the input TIFF scan")
        self._input_row.connect("activated", lambda _row: self.choose_input())
        input_frame.add(self._input_row)

        # Saved settings for the input (issue #74): shown, not applied —
        # converters always receive the untouched file.
        self._recipe_row = kit.plain_row(
            title="Saved settings",
            subtitle="None saved — defaults",
        )
        self._recipe_row.set_tooltip_text(
            "Settings saved beside this capture (.densilume.json); "
            "converters receive the untouched file"
        )
        input_frame.add(self._recipe_row)

        self._input_clear = Gtk.Button(label="Clear")
        self._input_clear.set_valign(Gtk.Align.CENTER)
        self._input_clear.set_tooltip_text("Clear the selected input file")
        self._input_clear.connect("clicked", self._on_clear_input)
        self._input_row.add_suffix(self._input_clear)

        # "Open in Develop" (issue #75; named for its new home in #257,
        # River R1): moves the input file to Develop's Edit view.
        self._input_edit = Gtk.Button(label=kit.OPEN_IN_DEVELOP_LABEL)
        self._input_edit.set_valign(Gtk.Align.CENTER)
        self._input_edit.set_tooltip_text("Open this scan in Develop to edit it")
        self._input_edit.set_sensitive(False)
        self._input_edit.connect("clicked", self._on_open_in_edit_input)
        self._input_row.add_suffix(self._input_edit)

        # --- Adapter selection ---
        adapter_frame = Adw.PreferencesGroup(
            title="Converter Adapters",
            description=(
                "Each selected adapter converts the scan into its own "
                "output folder, side by side."
            ),
        )
        body.append(adapter_frame)
        self._adapter_frame = adapter_frame

        # --- Frames (issue #5): multi-frame strip auto-detection ---
        self._frames_group = Adw.PreferencesGroup(
            title="Frames",
            description="Split a strip scan into individual photos first.",
        )
        body.append(self._frames_group)

        # --- Recovery options (issue #2) ---
        self._recovery_group, self._get_recovery_options = make_recovery_group()
        body.append(self._recovery_group)

        # --- Convert button ---
        button_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        button_box.set_halign(Gtk.Align.CENTER)
        button_box.set_margin_top(8)
        body.append(button_box)

        self._convert_button = Gtk.Button(label="Convert")
        self._convert_button.add_css_class("suggested-action")
        self._convert_button.add_css_class("pill")
        self._convert_button.set_size_request(200, 48)
        self._convert_button.set_tooltip_text("Run the selected converter adapters")
        set_accessible_label(self._convert_button, "Convert")
        self._convert_button.connect("clicked", self._on_convert)
        self._convert_button.set_sensitive(False)
        button_box.append(self._convert_button)

        # --- Progress: one sentence, "N of M …" (issue #255) ---
        self._progress_label = kit.status_line()
        body.append(self._progress_label)

        self._progress_bar = Gtk.ProgressBar()
        self._progress_bar.set_visible(False)
        body.append(self._progress_bar)

        # --- Results ---
        results_frame = Adw.PreferencesGroup(
            title="Results",
            description="How each adapter did on this scan.",
        )
        body.append(results_frame)
        self._results_frame = results_frame

        # Friendly empty state (issue #56): shown until the first
        # result row arrives. NOT tracked in _result_rows.
        self._results_empty_row = Adw.ActionRow(
            title="No results yet",
            subtitle="Run a conversion — each adapter's outcome lands here.",
        )
        self._results_empty_row.set_activatable(False)
        self._results_empty_row.add_prefix(
            Gtk.Image.new_from_icon_name("starred-symbolic")
        )
        results_frame.add(self._results_empty_row)

    def _populate_adapters(self):
        """Create one checkbox row per converter, in the "checking…" state.

        Whether a converter can run is NOT asked here (issue #176):
        ``is_available()`` can start a subprocess (``minilab --version``
        waits up to 30 s), so the window asks once per startup on a
        worker thread and hands the answer to
        ``apply_adapter_availability``. Until then every row is
        unticked and insensitive.
        """
        for adapter in get_all_adapters():
            name = adapter.name
            self._adapters[name] = adapter

            check = Gtk.CheckButton()
            check.set_active(False)
            check.set_sensitive(False)
            check.set_tooltip_text(adapter.description or name)
            # Screen readers announce the converter, as the row's title
            # shows it (issue #254).
            set_accessible_label(check, adapter.description or name)
            check.connect("toggled", self._on_adapter_toggled)

            row = Adw.ActionRow(
                title=adapter.description or name,
                subtitle=f"{name} (checking…)",
            )
            row.set_activatable(False)
            row.add_prefix(check)
            self._adapter_frame.add(row)
            self._adapter_rows[name] = {
                "row": row,
                "check": check,
                "available": False,
            }

    def get_adapters(self):
        """This pane's converter adapters, in row order."""
        return list(self._adapters.values())

    def apply_adapter_availability(self, availability):
        """Show which converters can run (issue #176). UI thread only.

        ``availability`` maps adapter name → bool; a name it lacks
        counts as unavailable. Available converters are ticked, then
        the saved selection (issue #3) is restored for them. The
        ``_loading`` guard keeps these programmatic changes from being
        saved as user changes.
        """
        saved = self._settings.get("adapters") if self._settings else None
        self._loading = True
        try:
            for name, info in self._adapter_rows.items():
                available = bool(availability.get(name, False))
                info["available"] = available
                info["row"].set_subtitle(name + ("" if available else " (unavailable)"))
                info["check"].set_sensitive(available)
                if available and saved and name in saved:
                    info["check"].set_active(bool(saved[name]))
                else:
                    info["check"].set_active(available)
        finally:
            self._loading = False
        self._update_convert_state()

    def set_input_path(self, path):
        """Set the input file path (called from the Scan pane)."""
        if path and Path(path).exists():
            changed = path != self._input_path
            self._input_path = path
            self._input_row.set_title(Path(path).name)
            self._input_row.set_subtitle(path)
            self._input_edit.set_sensitive(True)
            self._show_saved_settings(path)
            if changed:
                # Frame boxes belong to the scan they were detected
                # on; never let stale boxes convert against a new
                # input (issue #5).
                self._build_detect_row()
            self._update_convert_state()
        else:
            self._on_clear_input(None)

    def _show_saved_settings(self, path):
        """Load the input's recipe sidecar and show it (issue #74).

        Never raises: a missing sidecar reads "None saved — defaults";
        an unreadable one also raises a toast.
        """
        loaded = recipe.load_sidecar(path) if path else None
        if loaded is None or loaded["status"] == "missing":
            self._recipe_row.set_subtitle("None saved — defaults")
        elif loaded["status"] == "loaded":
            self._recipe_row.set_subtitle(
                f"{recipe.describe(loaded['recipe'])} "
                f"(recipe {loaded['hash'][:12]})"
            )
        else:
            newer = loaded["status"] == "newer"
            self._recipe_row.set_subtitle(
                "Saved by a newer version — defaults" if newer else "Unreadable — defaults"
            )
            kit.show_toast(
                self,
                recipe.unreadable_note(loaded["status"], Path(path).name, then="using"),
            )
        return loaded

    def request_stop(self):
        """Ask a running batch to stop (Escape, issue #8).

        Sets the flag checked between adapter launches and hides the
        progress bar. An adapter already in flight is not killed — it
        finishes; the stop takes effect before the next one.
        """
        self._stop_requested = True
        self._progress_bar.set_visible(False)

    def choose_input(self):
        """Ask for the input scan: the input row's chooser (issue #255).

        Ctrl+O is not this chooser any more: since #257 it opens files in
        Develop's Edit view (``EditPage.choose_files``).
        """
        folder = (
            self._settings.get("last_input_dir") if self._settings is not None else None
        )
        kit.choose_files(
            self,
            kit.OPEN,
            "Choose a scan TIFF",
            self._on_input_chosen,
            filters=[kit.file_filter("Image files", "*.tiff", "*.tif", "*.ppm")],
            folder=folder,
        )

    def _on_input_chosen(self, files):
        """The file dialog's answer: the scan to convert."""
        path = files[0].get_path()
        # get_path() is None for non-local files (remote URIs);
        # remember the folder only when there is one.
        if path and self._settings is not None:
            self._settings.set("last_input_dir", str(Path(path).parent))
        if path:
            kit.show_toast(self, f"Opened {Path(path).name}")
        self.set_input_path(path)

    def _on_clear_input(self, button):
        """Clear the selected input file."""
        self._input_path = None
        self._input_row.set_title("No file selected")
        self._input_row.set_subtitle(
            "Click to choose a TIFF scan, or scan one in Capture first"
        )
        self._input_edit.set_sensitive(False)
        self._recipe_row.set_subtitle("None saved — defaults")
        self._build_detect_row()  # frame boxes are meaningless now (issue #5)
        self._update_convert_state()

    def _on_open_in_edit_input(self, _button):
        """Send the input file to the Edit pane (issue #75)."""
        if not self._input_path:
            return
        root = self.get_ancestor(Gtk.Window)
        if root and hasattr(root, "open_in_edit"):
            root.open_in_edit([self._input_path])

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
        """Enable the convert buttons if we have input and adapters."""
        has_input = self._input_path is not None
        has_adapters = any(
            info["check"].get_active()
            for info in self._adapter_rows.values()
        )
        self._convert_button.set_sensitive(
            has_input and has_adapters and not self._converting
        )
        if self._frames_convert_button is not None:
            # The frames button additionally needs a checked frame;
            # it can never enable without one (issue #5).
            has_frames = any(
                entry["check"].get_active() for entry in self._frames_rows
            )
            self._frames_convert_button.set_sensitive(
                has_input and has_adapters and has_frames and not self._converting
            )

    def _get_selected_adapters(self):
        """Return names of adapters whose checkboxes are active."""
        return [
            name
            for name, info in self._adapter_rows.items()
            if info["check"].get_active() and info["available"]
        ]

    # --- Frames (issue #5): multi-frame strip auto-detection ---

    def _build_detect_row(self):
        """Reset the Frames group to its single 'Detect frames' row."""
        self._clear_frames_group()
        self._detect_row = Adw.ActionRow(
            title="Detect frames",
            subtitle=self._DETECT_SUBTITLE,
        )
        self._detect_row.set_activatable(True)
        self._detect_row.set_tooltip_text(
            "Find frame boundaries in a multi-frame strip scan"
        )
        set_accessible_label(self._detect_row, "Detect frames")
        self._detect_row.connect("activated", self._on_detect_frames)
        self._frames_group.add(self._detect_row)

    def _clear_frames_group(self):
        """Remove every row from the Frames group."""
        for entry in self._frames_rows:
            self._frames_group.remove(entry["row"])
        self._frames_rows = []
        for row in (self._frames_header_row, self._detect_row):
            if row is not None:
                self._frames_group.remove(row)
        self._frames_header_row = None
        self._detect_row = None
        self._frames_counter = None
        self._frames_convert_button = None
        self._update_convert_state()

    def _on_detect_frames(self, row):
        """Detect frames in the current input scan (issue #5)."""
        if not self._input_path:
            row.set_subtitle("Select an input scan first")
            GLib.timeout_add_seconds(5, self._restore_detect_subtitle, row)
            return

        row.set_subtitle("Detecting…")
        try:
            # Detection analyses a small thumbnail, so it is fast
            # enough to run directly on the GTK thread.
            result = detect_frames(self._input_path)
        except Exception as e:
            # detect_frames never raises by contract; this is belt
            # and braces so the pane always shows something honest.
            result = {"frames": [], "error": f"detection failed: {e}"}
        self._show_frames_result(result)

    def _restore_detect_subtitle(self, row):
        """One-shot timeout: put the detect row's subtitle back."""
        row.set_subtitle(self._DETECT_SUBTITLE)
        return GLib.SOURCE_REMOVE

    def _show_frames_result(self, result):
        """Replace the Frames group content with the outcome."""
        frames = result.get("frames") or []
        error = result.get("error")

        self._clear_frames_group()

        if error:
            header_title = str(error)
        elif not frames:
            header_title = "No frames detected — this scan has no inter-frame gaps"
        else:
            header_title = f"{len(frames)} frames detected ({result.get('axis')} strip)"

        header = kit.plain_row(title=header_title)
        header.set_activatable(False)
        set_accessible_label(header, header_title)
        self._frames_header_row = header
        self._frames_group.add(header)

        if not frames:
            # Nothing to select; the honest header says it all.
            self._update_convert_state()
            return

        counter = Gtk.Label()
        counter.set_tooltip_text("Frames selected for conversion")
        set_accessible_label(counter, "Selected frames counter")
        header.add_suffix(counter)
        self._frames_counter = counter

        button = Gtk.Button(label="Convert Selected Frames")
        button.add_css_class("suggested-action")
        button.add_css_class("pill")
        button.set_tooltip_text(
            "Convert every checked frame with the selected adapters"
        )
        set_accessible_label(button, "Convert Selected Frames")
        button.connect("clicked", self._on_convert_frames)
        header.add_suffix(button)
        self._frames_convert_button = button

        for number, box in enumerate(frames, start=1):
            check = Gtk.CheckButton()
            check.set_active(True)
            check.set_tooltip_text("Convert this frame")
            check.connect("toggled", self._on_frame_toggled)

            frame_row = Adw.ActionRow(
                title=f"Frame {number}",
                subtitle=(
                    f"{box['x1'] - box['x0']} × {box['y1'] - box['y0']}"
                    f" px at ({box['x0']}, {box['y0']})"
                ),
            )
            frame_row.set_activatable(False)
            frame_row.add_prefix(check)
            self._frames_group.add(frame_row)
            # "number" is the frame's own number, which names its files
            # whichever frames are ticked (issue #214).
            self._frames_rows.append(
                {"row": frame_row, "check": check, "box": box, "number": number}
            )

        self._update_frame_counter()
        self._update_convert_state()

    def _update_frame_counter(self):
        """Refresh the 'selected/total' counter label."""
        if self._frames_counter is None:
            return
        total = len(self._frames_rows)
        selected = sum(
            1 for entry in self._frames_rows if entry["check"].get_active()
        )
        self._frames_counter.set_text(f"{selected}/{total} selected")

    def _on_frame_toggled(self, check):
        """Frame checkbox changed: counter and button state only.

        The selection is deliberately transient — it is not persisted
        to settings (out of scope for issue #5).
        """
        self._update_frame_counter()
        self._update_convert_state()

    def _on_convert_frames(self, button):
        """Convert every checked frame with the selected adapters."""
        if self._converting or not self._input_path:
            return

        checked = [e for e in self._frames_rows if e["check"].get_active()]
        selected = self._get_selected_adapters()
        if not checked or not selected:
            return

        input_dir = str(Path(self._input_path).parent)
        base_name = Path(self._input_path).stem
        frames_dir = os.path.join(input_dir, f"{base_name}_frames")
        # Made before the pane goes busy: a folder that can't be
        # written ends here with an error, Convert still clickable
        # (issue #211).
        if not self._make_output_folder(
            frames_dir, "Frames not converted", FRAMES_ACTION
        ):
            return

        self._banner.clear(FRAMES_ACTION)  # a new try: its last error is over
        self._converting = True
        self._stop_requested = False
        self._convert_button.set_sensitive(False)
        if self._frames_convert_button is not None:
            self._frames_convert_button.set_sensitive(False)
        self._progress_bar.set_visible(True)
        self._progress_bar.set_fraction(0.0)

        # Extract phase: crop every checked frame out of the ORIGINAL
        # scan (read-only) into <stem>_frames/frame_NN.tif, NN being the
        # frame's own number. A name an earlier run used (the crop or
        # its _converted folder) is skipped for frame_NN-2.tif, … so
        # no frame or result is ever overwritten (issue #214).
        total_frames = len(checked)
        extracted = []
        not_extracted = []  # names of the frames that were not cut out
        for position, entry in enumerate(checked, start=1):
            number = entry["number"]
            self._show_progress(
                FRAMES_EXTRACTED.running(
                    len(extracted), total_frames, len(not_extracted)
                )
            )
            frame_path = None
            try:
                frame_path = claim_frame_path(frames_dir, number)
            except OSError as e:
                outcome = {"success": False, "error": str(e), "path": None}
            else:
                outcome = extract_frame(self._input_path, entry["box"], frame_path)
            if outcome.get("success") and outcome.get("path"):
                # (frame number, path): the batch labels name the frame.
                extracted.append((number, outcome["path"]))
            else:
                if frame_path is not None:
                    # Never leave the claimed name behind as an empty or
                    # half-written frame.
                    try:
                        os.remove(frame_path)
                    except OSError:
                        pass
                    stem = Path(frame_path).stem
                else:
                    stem = f"frame_{number:02d}"
                not_extracted.append(stem)
                # Skip honestly: the failure becomes a result row.
                self._add_result_row(
                    f"{stem} · extract",
                    {
                        "status": "error",
                        "message": outcome.get("error")
                        or "frame extraction failed",
                    },
                )

        # Nested batch: every extracted frame × every selected adapter.
        # Each item keeps the folder its run goes UNDER; the run's own
        # folder is claimed only when it starts (issue #212).
        items = []
        for position, frame_path in extracted:
            frame_stem = Path(frame_path).stem
            for name in selected:
                out_parent = os.path.join(frames_dir, f"{frame_stem}_converted")
                items.append((position, frame_path, name, out_parent))

        if not items:
            # Every extraction failed; restore the pane honestly.
            self._converting = False
            self._show_progress(
                FRAMES_EXTRACTED.finished(0, total_frames, len(not_extracted))
            )
            self._banner.show(
                "No frame could be extracted from the scan",
                FRAMES_FAILED_NEXT_STEP,
                action=FRAMES_ACTION,
            )
            self._progress_bar.set_visible(False)
            self._update_convert_state()
            return

        self._frame_batch = {
            "items": items,
            "total": len(items),
            "next_index": 0,
            "launched": 0,
            "reported": 0,
            "succeeded": 0,
            "failed": [],
            # A frame that was not cut out still counts: none of its
            # conversions can run, so each one is a failed conversion.
            "not_extracted": not_extracted,
            "missed": len(not_extracted) * len(selected),
            "options": self._get_recovery_options(),
        }
        self._frame_launch_next()

    def _frame_launch_next(self):
        """Launch the next frames-batch item, honouring the stop flag."""
        batch = self._frame_batch
        if batch is None:
            return
        if self._stop_requested:
            self._frame_batch_finalize(stopped=True)
            return
        if batch["next_index"] >= batch["total"]:
            self._frame_batch_finalize(stopped=False)
            return

        index = batch["next_index"]
        _position, frame_path, name, out_parent = batch["items"][index]
        self._show_progress(
            CONVERSIONS_FINISHED.running(*_frame_counts(batch))
        )
        adapter = self._adapters[name]
        options = batch["options"]

        def run_one(adapter=adapter, frame_path=frame_path, name=name,
                    out_parent=out_parent, index=index, options=options):
            try:
                # A fresh folder per run: an earlier conversion's results
                # are never overwritten (issue #212).
                out_dir = new_output_dir(out_parent, name)
                result = run_with_recovery(adapter, frame_path, out_dir, options)
            except Exception as e:
                result = e
            GLib.idle_add(self._frame_item_done, index, result)

        # One item at a time: the next launches from the completion
        # callback, so Escape between items stops the batch honestly
        # (same contract as issue #8: in-flight work finishes).
        threading.Thread(target=run_one, daemon=True).start()
        batch["next_index"] = index + 1
        batch["launched"] += 1

    def _frame_item_done(self, index, result):
        """Idle callback: one frames-batch conversion finished."""
        batch = self._frame_batch
        if batch is None:
            return  # stale callback after the batch was finalized

        _position, frame_path, name, _out_parent = batch["items"][index]
        if isinstance(result, Exception):
            info = {"status": "error", "message": str(result)}
        else:
            info = {
                "status": "pass" if result.exit_code == 0 else "fail",
                "outputs": result.outputs,
                "stats": result.image_stats,
                "warnings": result.warnings,
                "duration": result.duration_seconds,
            }

        label = f"{Path(frame_path).stem} · {name}"
        if info["status"] == "pass":
            batch["succeeded"] += 1
        else:
            batch["failed"].append(label)
        batch["reported"] += 1
        self._progress_bar.set_fraction(batch["reported"] / batch["total"])

        self._add_result_row(label, info)

        if self._stop_requested:
            # Stop before launching the next item. With the
            # sequential chain nothing else is in flight.
            if batch["reported"] >= batch["launched"]:
                self._frame_batch_finalize(stopped=True)
            return

        if batch["next_index"] >= batch["total"]:
            self._frame_batch_finalize(stopped=False)
        else:
            self._frame_launch_next()

    def _frame_batch_finalize(self, stopped):
        """Finish the frames batch and restore the pane (issues #5, #255).

        The status line and the toast say the same sentence; failed
        conversions and frames that were not cut out also raise a banner
        with the next step.
        """
        batch = self._frame_batch
        self._frame_batch = None
        self._converting = False
        counts = _frame_counts(batch)
        if stopped:
            summary = CONVERSIONS_FINISHED.stopped(*counts)
        else:
            summary = CONVERSIONS_FINISHED.finished(*counts)
        self._show_progress(summary)
        kit.show_toast(self, summary)
        problems = []
        if batch["not_extracted"]:
            problems.append(_not_extracted_problem(batch["not_extracted"]))
        if batch["failed"]:
            problems.append(_failed_problem(batch["failed"], "conversions"))
        if problems:
            self._banner.show(
                "; ".join(problems),
                CONVERSION_FAILED_NEXT_STEP,
                action=FRAMES_ACTION,
                announce=False,  # the summary toast above says it failed
            )
        self._progress_bar.set_visible(False)
        self._update_convert_state()

    def _show_progress(self, text):
        """Show the run's sentence here and on the status bar (issue #257).

        While a run goes on the status bar's jobs line shows the same
        sentence; once the run has ended (``_converting`` is False) it
        leaves the status bar.
        """
        self._progress_label.set_text(text)
        kit.report_activity(
            self, RUN_ACTIVITY, kit.ACTIVITY_WORK, text, self._converting
        )

    def _make_output_folder(self, folder, not_started, action):
        """Create a run's output folder on the GTK thread (issue #211).

        Returns True when the folder exists. When it can't be created
        (a read-only mount, another user's folder) the banner says the
        run did not start and why, and the pane is left ready: this
        runs before the pane is marked busy, so nothing stays greyed
        out. ``not_started`` opens the message; ``action`` is the run.
        """
        try:
            os.makedirs(folder, exist_ok=True)
        except OSError as e:
            reason = e.strerror or str(e)
            self._show_progress("")
            self._banner.show(
                f"{not_started} — can't create {folder}: {reason}",
                FOLDER_FAILED_NEXT_STEP,
                action=action,
            )
            self._progress_bar.set_visible(False)
            self._update_convert_state()
            return False
        return True

    def _on_convert(self, button):
        """Run the selected adapters on the input file, one at a time.

        Issue #211: the converters run one after another (as Convert
        Selected Frames does), so Escape stops honestly between them
        and the run wraps up only when every converter that started
        has reported back.
        """
        if self._converting or not self._input_path:
            return

        selected = self._get_selected_adapters()
        if not selected:
            return

        # Output directory next to the input, made before the pane
        # goes busy (issue #211). The run keeps the file it started
        # on, even if the input row changes while it runs.
        input_path = self._input_path
        input_dir = str(Path(input_path).parent)
        base_name = Path(input_path).stem
        output_base = os.path.join(input_dir, f"{base_name}_converted")
        if not self._make_output_folder(
            output_base, "Conversion not started", CONVERT_ACTION
        ):
            return

        self._banner.clear(CONVERT_ACTION)  # a new try: its last error is over
        self._converting = True
        try:
            self._convert_button.set_sensitive(False)
            self._results = {}
            # The file this batch converts travels with its results, so
            # Export archives it as the original (issue #206).
            self._results_input_path = input_path
            self._stop_requested = False
            self._progress_bar.set_visible(True)
            self._progress_bar.set_fraction(0.0)
            kit.show_toast(self, "Conversion started")

            self._convert_batch = {
                "names": selected,
                "total": len(selected),
                "next_index": 0,
                "launched": 0,
                "reported": 0,
                "input_path": input_path,
                "output_base": output_base,
                "options": self._get_recovery_options(),
            }
            self._convert_launch_next()
        except Exception as e:
            # Nothing may leave the pane greyed out (issue #211).
            self._convert_batch = None
            self._converting = False
            self._show_progress("")
            self._banner.show(
                f"Conversion not started — {e}", RETRY_NEXT_STEP, action=CONVERT_ACTION
            )
            self._progress_bar.set_visible(False)
            self._update_convert_state()

    def _convert_launch_next(self):
        """Launch the next converter of a Convert run, honouring Stop.

        A run whose every converter already ran ends as "Done" even
        if Escape came during the last one: nothing was left to stop.
        """
        batch = self._convert_batch
        if batch is None:
            return
        if batch["next_index"] >= batch["total"]:
            self._convert_batch_finalize(stopped=False)
            return
        if self._stop_requested:
            self._convert_batch_finalize(stopped=True)
            return

        index = batch["next_index"]
        name = batch["names"][index]
        passed, failed = self._convert_counts()
        self._show_progress(
            CONVERTERS_FINISHED.running(passed, batch["total"], len(failed))
        )
        adapter = self._adapters[name]
        input_path = batch["input_path"]
        output_base = batch["output_base"]
        options = batch["options"]

        def run_one():
            try:
                # Made inside the try: a converter whose folder can't
                # be created gets an error row, and the run goes on.
                # A fresh folder per run (<adapter>, <adapter>-2, …):
                # converting the same scan again never overwrites the
                # earlier results (issue #212).
                out_dir = new_output_dir(output_base, name)
                result = run_with_recovery(adapter, input_path, out_dir, options)
            except Exception as e:
                result = e
            GLib.idle_add(self._convert_item_done, index, result)

        # One converter at a time: the next launches from the
        # completion callback, so Escape between converters stops the
        # run honestly — the one in flight finishes (issues #8, #211).
        threading.Thread(target=run_one, daemon=True).start()
        batch["next_index"] = index + 1
        batch["launched"] += 1

    def _convert_item_done(self, index, result):
        """Idle callback: one converter of a Convert run finished."""
        batch = self._convert_batch
        if batch is None:
            return  # stale callback after the run was finalized

        name = batch["names"][index]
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

        batch["reported"] += 1
        self._progress_bar.set_fraction(batch["reported"] / batch["total"])

        self._add_result_row(name, self._results[name])

        if batch["reported"] < batch["launched"]:
            return  # wrap up only once every launched converter reported
        self._convert_launch_next()

    def _convert_counts(self):
        """``(passed, failed names)`` of the converters this run reported."""
        passed = sum(1 for r in self._results.values() if r["status"] == "pass")
        failed = [name for name, r in self._results.items() if r["status"] != "pass"]
        return passed, failed

    def _convert_batch_finalize(self, stopped):
        """Finish a Convert run, restore the pane and feed Compare.

        The status line and the toast say the same sentence (issue
        #255); failed converters also raise a banner with the next step.
        """
        batch = self._convert_batch
        self._convert_batch = None
        self._converting = False
        passed, failed = self._convert_counts()
        counts = (passed, batch["total"], len(failed))
        if stopped:
            summary = CONVERTERS_FINISHED.stopped(*counts)
        else:
            summary = CONVERTERS_FINISHED.finished(*counts)
        self._show_progress(summary)
        kit.show_toast(self, summary)
        if failed:
            self._banner.show(
                _failed_problem(failed, "converters"),
                CONVERSION_FAILED_NEXT_STEP,
                action=CONVERT_ACTION,
                announce=False,  # the summary toast above says it failed
            )
        self._progress_bar.set_visible(False)
        self._update_convert_state()

        # Notify the Compare pane with every converter that ran.
        if self._results:
            root = self.get_ancestor(Gtk.Window)
            if root and hasattr(root, "on_convert_complete"):
                root.on_convert_complete(
                    self._results, input_path=self._results_input_path
                )

    def _add_result_row(self, name, info):
        """Add a result row to the Results group."""
        self._results_empty_row.set_visible(False)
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

        row = kit.plain_row(title=name, subtitle=subtitle)
        row.set_activatable(False)
        status_icon = Gtk.Image.new_from_icon_name(icon)
        row.add_prefix(status_icon)
        if status == "pass":
            # "Open in Develop" (issue #75; #257, River R1): TIFF outputs
            # of a passing run can go straight to Develop's Edit view.
            tiff_outputs = [
                output
                for output in info.get("outputs", [])
                if Path(str(output)).suffix.lower() in (".tif", ".tiff")
            ]
            if tiff_outputs:
                edit_button = Gtk.Button(label=kit.OPEN_IN_DEVELOP_LABEL)
                edit_button.set_valign(Gtk.Align.CENTER)
                edit_button.set_tooltip_text("Open these outputs in Develop to edit them")
                edit_button.connect("clicked", self._on_edit_outputs, tiff_outputs)
                row.add_suffix(edit_button)
        self._results_frame.add(row)
        self._result_rows.append(row)

    def _on_edit_outputs(self, _button, outputs):
        """Send one result row's TIFF outputs to the Edit pane (issue #75)."""
        root = self.get_ancestor(Gtk.Window)
        if root and hasattr(root, "open_in_edit"):
            root.open_in_edit(list(outputs))
