"""Export pane — archive a chosen positive with its original scan.

Shows the ready-for-export items (from the last conversion), lets the
user pick an output directory, and writes the original + chosen
positive + JSON manifest + contact sheet. With the ``Raw archive``
switch on (issue #112) it writes the untouched capture and its
settings instead — no rendered positive.
"""

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, Gtk, GLib

import os
import threading
from pathlib import Path
from datetime import datetime

from ..icc import (
    CUSTOM_LABEL,
    DEFAULT_INTENT,
    INTENTS,
    NAMED_PROFILES,
    available_choices,
    available_working_spaces,
    get_intent_label,
    get_profile,
    get_working_space,
)
from . import kit
from .a11y import set_accessible_label


# --- the colour wording (issues #4, #108, #205, #284) ---------------------

#: The Color Profile group's description: what is converted, and what is
#: archived unchanged instead (issues #108, #205).
PROFILE_GROUP_DESCRIPTION = (
    "The archived positive's colours are converted to the output profile, "
    "which is embedded in the file. Only an 8-bit TIFF can be converted; a "
    "JPEG, a 16-bit file or a picture the profile does not match is archived "
    "without it, unchanged, and the export says so."
)
PROFILE_ROW_TITLE = "Output profile"
PROFILE_ROW_SUBTITLE = "Keep sRGB unless you know you need another"
PROFILE_ROW_TOOLTIP = "ICC profile the exported positive's colours are converted to"
INTENT_ROW_TITLE = "Rendering intent"
#: Measured in issue #108: the built-in profiles have no tables of their
#: own for an intent to choose from.
INTENT_ROW_SUBTITLE = (
    "Usually matters only with a custom profile: between sRGB, Adobe RGB and "
    "ProPhoto all four give the same colours"
)
INTENT_ROW_TOOLTIP = "How colours that do not fit the output profile are changed"
WORKING_ROW_TITLE = "Working space"
WORKING_ROW_SUBTITLE = (
    "For new edits and scans. Saved edits, and files with their own profile, "
    "keep theirs"
)
WORKING_ROW_TOOLTIP = "Colour space that new edits and scans are made in"
#: The completion status line when the profile was left out; ``reason``
#: is the plain-language reason from ``studio.icc`` (issue #284).
PROFILE_SKIPPED_TEXT = "{label} was not embedded. {reason}"
EXPORT_COMPLETE_TOAST = "Export complete"
EXPORT_COMPLETE_NO_PROFILE_TOAST = "Export complete — no ICC profile embedded"
#: The error banner's next step when an export fails (issue #255).
EXPORT_FAILED_NEXT_STEP = (
    "Check that the destination folder exists, can be written and has free "
    "space, then click Export Archive again."
)




def _choice_row(title, subtitle, tooltip, labels, selected):
    """An ``Adw.ComboRow`` offering ``labels`` with ``selected`` chosen."""
    row = Adw.ComboRow(title=title, subtitle=subtitle)
    row.set_model(Gtk.StringList.new(labels))
    row.set_selected(selected)
    row.set_tooltip_text(tooltip)
    set_accessible_label(row, title)
    return row


class ExportPage(Gtk.Box):
    """Export pane for archiving conversion results."""

    def __init__(self, settings=None, **kwargs):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=16, **kwargs)

        self._settings = settings
        self._original_path = None
        self._selected_output = None
        self._adapter_results = None
        self._exporting = False
        self._custom_path = None
        self._profile_note = None
        #: The label of the profile the last export tried to embed.
        self._profile_label = None

        self._build_ui()
        self._apply_settings()

    def _build_ui(self):
        # --- Header ---
        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        title_icon = Gtk.Image.new_from_icon_name("document-save-symbolic")
        title_icon.add_css_class("page-title-icon")
        title_icon.set_pixel_size(24)
        header.append(title_icon)
        title = Gtk.Label(label="Export")
        title.add_css_class("page-title")
        title.set_halign(Gtk.Align.START)
        header.append(title)

        # --- Errors (issue #255): top of the pane, under the header ---
        self._banner = kit.ErrorBanner(pane="Export")
        kit.add_pane_heading(self, header, self._banner)

        # --- Everything below the heading scrolls (issue #407) ---
        body = kit.create_pane_body()
        self.append(body)

        # --- Export summary (with a friendly empty state) ---
        summary_frame = Adw.PreferencesGroup(
            title="Ready for Export",
            description="The chosen positive and its original scan, ready to archive.",
        )
        body.append(summary_frame)
        self._summary_frame = summary_frame

        self._summary_row = kit.plain_row(
            title="Nothing to export yet",
            subtitle=(
                "Convert a scan, then pick a positive in the Compare "
                "pane — it shows up here."
            ),
        )
        self._summary_row.set_activatable(False)
        self._summary_row.add_prefix(
            Gtk.Image.new_from_icon_name("document-save-symbolic")
        )
        summary_frame.add(self._summary_row)

        # --- Output directory ---
        output_frame = Adw.PreferencesGroup(
            title="Output Directory",
            description="A timestamped archive folder is written inside it.",
        )
        body.append(output_frame)

        self._output_row = Adw.ActionRow(
            title="Choose destination…",
            subtitle="Click to select where the archive will be written",
        )
        self._output_row.set_activatable(True)
        self._output_row.set_tooltip_text("Choose the directory for the export archive")
        self._output_row.connect("activated", self._on_choose_dir)
        output_frame.add(self._output_row)

        self._output_label = Gtk.Label(label="Not selected")
        self._output_label.add_css_class("dim-label")
        self._output_row.add_suffix(self._output_label)

        # --- Color profile (issue #4) ---
        profile_frame = Adw.PreferencesGroup(
            title="Color Profile",
            description=PROFILE_GROUP_DESCRIPTION,
        )
        body.append(profile_frame)

        # Restored state first, then signal connections (same pattern
        # as the Options group) so programmatic selection is not a
        # user change.
        self._profile_ids = available_choices()
        self._profile_row = Adw.ComboRow(
            title=PROFILE_ROW_TITLE, subtitle=PROFILE_ROW_SUBTITLE
        )
        labels = Gtk.StringList()
        for profile_id in self._profile_ids:
            labels.append(
                NAMED_PROFILES[profile_id]["label"]
                if profile_id in NAMED_PROFILES
                else CUSTOM_LABEL
            )
        self._profile_row.set_model(labels)
        self._profile_row.set_tooltip_text(PROFILE_ROW_TOOLTIP)
        saved_profile = (
            self._settings.get("export_profile", "srgb") if self._settings else "srgb"
        )
        initial = (
            self._profile_ids.index(saved_profile)
            if saved_profile in self._profile_ids
            else 0
        )
        self._profile_row.set_selected(initial)
        set_accessible_label(self._profile_row, f"{PROFILE_ROW_TITLE} (ICC)")
        profile_frame.add(self._profile_row)
        self._profile_row.connect("notify::selected", self._on_profile_changed)

        self._custom_row = kit.plain_row(
            title="Custom profile file",
            subtitle="Click to choose an .icc/.icm file",
        )
        self._custom_row.set_activatable(True)
        self._custom_row.set_tooltip_text("Choose a custom .icc/.icm profile file")
        self._custom_row.connect("activated", self._on_choose_custom_profile)
        profile_frame.add(self._custom_row)
        saved_custom = (
            self._settings.get("custom_profile_path") if self._settings else None
        )
        if saved_custom and os.path.isfile(str(saved_custom)):
            self._custom_path = str(saved_custom)
            self._custom_row.set_subtitle(os.path.basename(self._custom_path))

        # Rendering intent and working space (issue #108).
        saved_intent = (
            self._settings.get("export_intent") if self._settings else DEFAULT_INTENT
        )
        self._intent_ids = list(INTENTS)
        self._intent_row = _choice_row(
            INTENT_ROW_TITLE,
            INTENT_ROW_SUBTITLE,
            INTENT_ROW_TOOLTIP,
            [get_intent_label(intent) for intent in self._intent_ids],
            self._intent_ids.index(
                saved_intent if saved_intent in self._intent_ids else DEFAULT_INTENT
            ),
        )
        self._intent_row.connect("notify::selected", self._on_intent_changed)
        profile_frame.add(self._intent_row)

        self._working_ids = available_working_spaces()
        self._working_row = _choice_row(
            WORKING_ROW_TITLE,
            WORKING_ROW_SUBTITLE,
            WORKING_ROW_TOOLTIP,
            [NAMED_PROFILES[choice]["label"] for choice in self._working_ids],
            self._working_ids.index(get_working_space(self._settings)),
        )
        self._working_row.connect("notify::selected", self._on_working_space_changed)
        profile_frame.add(self._working_row)

        # --- Options ---
        options_frame = Adw.PreferencesGroup(
            title="Options",
            description="Extras written alongside the archived files.",
        )
        body.append(options_frame)

        # Raw archive (issue #112): an untouched capture and its
        # settings, no rendered positive. Not restored — it is a
        # per-export choice, not a setting.
        self._raw_archive_row = Adw.SwitchRow(
            title="Raw archive",
            subtitle="Untouched capture and its settings — no rendered positive",
        )
        options_frame.add(self._raw_archive_row)
        self._raw_archive_row.connect("notify::active", self._on_raw_archive_toggled)

        # Restored state first, then signal connections, so programmatic
        # set_active/set_value calls don't count as user changes.
        self._contact_sheet_check = Gtk.CheckButton(label="Generate contact sheet")
        self._contact_sheet_check.set_active(
            bool(self._settings.get("contact_sheet", True))
            if self._settings
            else True
        )
        self._contact_sheet_check.set_tooltip_text(
            "Also write a JPEG contact sheet of all outputs"
        )
        contact_row = Adw.ActionRow(title="Contact Sheet")
        contact_row.set_activatable(False)
        contact_row.add_prefix(self._contact_sheet_check)
        options_frame.add(contact_row)
        self._contact_sheet_check.connect("toggled", self._on_contact_sheet_toggled)

        # JPEG quality for the contact sheet (issue #3).
        self._quality_spin = kit.leave_wheel_to_pane(
            Gtk.SpinButton.new_with_range(1, 100, 1)
        )
        self._quality_spin.set_value(
            int(self._settings.get("jpeg_quality", 95)) if self._settings else 95
        )
        self._quality_spin.set_valign(Gtk.Align.CENTER)
        self._quality_spin.set_tooltip_text("JPEG quality for the contact sheet (1–100)")
        set_accessible_label(self._quality_spin, "JPEG quality for the contact sheet")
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
        body.append(button_box)

        self._export_button = Gtk.Button(label="Export Archive")
        self._export_button.add_css_class("suggested-action")
        self._export_button.add_css_class("pill")
        self._export_button.set_size_request(200, 48)
        self._export_button.set_tooltip_text("Export the archive (Ctrl+E)")
        set_accessible_label(self._export_button, "Export Archive")
        self._export_button.connect("clicked", self._on_export)
        self._export_button.set_sensitive(False)
        button_box.append(self._export_button)

        # --- Status ---
        self._status_label = Gtk.Label()
        self._status_label.set_wrap(True)
        body.append(self._status_label)

        self._progress_bar = Gtk.ProgressBar()
        self._progress_bar.set_visible(False)
        body.append(self._progress_bar)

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

        if selected_output and original_path:
            self._summary_row.set_title("Ready to export")
            size_kb = Path(selected_output).stat().st_size // 1024 if Path(selected_output).exists() else 0
            self._summary_row.set_subtitle(
                f"Selected: {Path(selected_output).name} "
                f"({size_kb // 1024} MiB) from {Path(original_path).name}"
            )
        elif selected_output:
            # Never "Ready" without an original to archive (#206).
            self._summary_row.set_title("Original scan unknown")
            self._summary_row.set_subtitle(
                f"Selected: {Path(selected_output).name} — convert its "
                "scan again in the Convert pane to export it"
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

    def _selected_profile_id(self):
        """The profile choice id currently selected in the combo."""
        index = self._profile_row.get_selected()
        if 0 <= index < len(self._profile_ids):
            return self._profile_ids[index]
        return "srgb"

    def _on_profile_changed(self, row, param):
        """Persist the ICC profile choice when the user changes it."""
        if self._settings is not None:
            self._settings.set("export_profile", self._selected_profile_id())

    def _get_intent(self):
        """The rendering intent currently selected (an ``icc.INTENTS`` id)."""
        return self._intent_ids[self._intent_row.get_selected()]

    def _on_intent_changed(self, _row, _param):
        """Persist the rendering intent when the user changes it."""
        if self._settings is not None:
            self._settings.set("export_intent", self._get_intent())

    def _on_working_space_changed(self, row, _param):
        """Persist the working space when the user changes it."""
        if self._settings is not None:
            self._settings.set("working_space", self._working_ids[row.get_selected()])

    def _on_choose_custom_profile(self, row):
        """Ask for a custom ICC profile file (issue #255)."""
        start = (
            str(Path(self._custom_path).parent)
            if getattr(self, "_custom_path", None)
            else None
        )
        kit.choose_files(
            self,
            kit.OPEN,
            "Choose an ICC profile",
            self._on_custom_profile_chosen,
            filters=[kit.file_filter("ICC profiles", "*.icc", "*.icm")],
            folder=start,
        )

    def _on_custom_profile_chosen(self, files):
        """The file dialog's answer: the custom ICC profile."""
        path = files[0].get_path()
        if path:
            self._custom_path = path
            self._custom_row.set_subtitle(os.path.basename(path))
            if self._settings is not None:
                self._settings.set("custom_profile_path", str(path))

    def _on_choose_dir(self, row):
        """Ask for the export destination folder (issue #255)."""
        folder = (
            self._settings.get("last_output_dir") if self._settings is not None else None
        )
        kit.choose_files(
            self,
            kit.SELECT_FOLDER,
            "Choose export destination",
            self._on_dir_chosen,
            folder=folder,
        )

    def _on_dir_chosen(self, files):
        """The folder dialog's answer: the export destination."""
        path = files[0].get_path()
        if path:
            self._output_dir = path
            self._output_label.set_text(path)
            if self._settings is not None:
                self._settings.set("last_output_dir", str(path))
            self._update_export_state()
            kit.show_toast(self, "Export destination set")

    def _on_raw_archive_toggled(self, _row, _param):
        """A raw archive needs no positive (issue #112)."""
        self._update_export_state()

    def _update_export_state(self):
        """Enable the export button when we have everything we need.

        A raw archive (issue #112) is the untouched capture and its
        settings, so with the ``Raw archive`` switch on only the capture
        is required — no rendered positive.
        """
        has_output = getattr(self, "_output_dir", None) is not None
        if self._raw_archive_row.get_active():
            has_data = self._original_path is not None
        else:
            has_data = self._selected_output is not None and self._original_path is not None
        self._export_button.set_sensitive(has_output and has_data and not self._exporting)

    def _on_export(self, button):
        """Run the export."""
        if self._exporting:
            return
        output_dir = getattr(self, "_output_dir", None)
        raw_archive = self._raw_archive_row.get_active()
        if not output_dir or not self._original_path:
            return
        if not raw_archive and not self._selected_output:
            return

        self._exporting = True
        self._banner.clear()  # a new try: the last error no longer applies
        self._export_button.set_sensitive(False)
        self._status_label.set_text("Exporting…")
        self._progress_bar.set_visible(True)
        self._progress_bar.pulse()

        # Create a timestamped subdirectory
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        archive_dir = os.path.join(output_dir, f"lumenosity_{timestamp}")

        if raw_archive:
            # The untouched capture and its settings — no positive to
            # profile or contact-sheet (issue #112).
            self._profile_note = None

            def do_export():
                try:
                    from ..export import export_raw_archive

                    result = export_raw_archive(
                        original_path=self._original_path,
                        output_dir=archive_dir,
                    )
                    GLib.idle_add(self._export_done, result, True)
                except ImportError:
                    GLib.idle_add(
                        self._export_done,
                        {"ok": False, "errors": ["Export module not yet available"]},
                        True,
                    )
                except Exception as e:
                    GLib.idle_add(
                        self._export_done, {"ok": False, "errors": [str(e)]}, True
                    )

            thread = threading.Thread(target=do_export, daemon=True)
            thread.start()
            return

        want_contact_sheet = self._contact_sheet_check.get_active()
        jpeg_quality = int(self._quality_spin.get_value_as_int())

        # Resolve the ICC profile choice (issue #4). Unavailable choices
        # are recorded honestly and surfaced after the export.
        profile = get_profile(
            self._selected_profile_id(),
            custom_path=getattr(self, "_custom_path", None),
        )
        icc_entry = {
            "choice": profile["choice"],
            "label": profile["label"],
            "description": profile["description"],
            "source": profile["source"],
            "available": profile["available"],
        }
        if profile["error"]:
            icc_entry["error"] = profile["error"]
        self._profile_note = (
            None if profile["available"] and profile["bytes"]
            else f"ICC profile not assigned: {profile['error']}"
        )
        self._profile_label = profile["label"]
        options = {"jpeg_quality": jpeg_quality, "icc_profile": icc_entry}
        intent = self._get_intent()

        def do_export():
            try:
                from ..export import export_scan, generate_contact_sheet

                result = export_scan(
                    original_path=self._original_path,
                    selected_output_path=self._selected_output,
                    output_dir=archive_dir,
                    adapter_results=self._adapter_results or {},
                    options=options,
                    icc_profile_bytes=profile["bytes"],
                    convert_intent=intent,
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

    def _export_done(self, result, raw_archive=False):
        """Handle export completion.

        A raw-archive result (issue #112) reports the archive folder
        and its manifest: there is no rendered positive to report. It
        also names the capture it archived, which for a scan's
        ``_adjusted`` or deep file is not the file shown (issue #195).
        """
        self._exporting = False
        self._progress_bar.set_visible(False)
        self._export_button.set_sensitive(True)

        ok = result.get("ok") if raw_archive else result.get("success")
        if ok:
            manifest = result.get("manifest_path", "")
            if raw_archive:
                done = result.get("archive_dir", "")
            else:
                done = result.get("positive_path", "")
            status = f"Export complete: {done}\n"
            # The capture a raw archive holds can differ from the file
            # shown here (issue #195): name the one actually archived.
            capture = result.get("capture_path") if raw_archive else None
            if capture:
                status += f"Archived capture: {os.path.basename(capture)}\n"
            status += f"Manifest: {manifest}"
            skipped = None if raw_archive else result.get("icc_skip_reason")
            if self._profile_note:
                status += f"\n{self._profile_note}"
            elif result.get("errors"):
                status += f"\n{'; '.join(result['errors'])}"
            if skipped:
                status += "\n" + PROFILE_SKIPPED_TEXT.format(
                    label=self._profile_label or "The profile", reason=skipped
                )
            self._status_label.set_text(status)
            kit.show_toast(
                self,
                EXPORT_COMPLETE_NO_PROFILE_TOAST if skipped else EXPORT_COMPLETE_TOAST,
            )
        else:
            errors = result.get("errors") or ["unknown error"]
            self._status_label.set_text("")
            self._banner.show(
                f"Export failed: {'; '.join(str(e) for e in errors)}",
                EXPORT_FAILED_NEXT_STEP,
            )
