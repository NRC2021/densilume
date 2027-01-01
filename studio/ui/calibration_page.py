"""Calibration pane — measure film base density (Dmin) from a scan.

Lets the user load a scan, select a rectangular region of unexposed
film base, and measure its density. The measured Dmin can be saved
as a darktable negadoctor XMP preset and reused by the darktable
adapter for more accurate colour inversion.
"""

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, Gtk, GdkPixbuf

from pathlib import Path
from datetime import datetime

from . import kit
from .. import app_dirs
from ..negadoctor_xmp import save_measured_preset


#: The presets' folder below a converter-tools folder.
XMP_FOLDER = Path("share") / "xmp"

#: The last line after a preset is saved: what the file is for, in words
#: for a photographer (issue #255; it replaced a line of adapter code).
PRESET_SAVED_NOTE = (
    "The Convert pane still converts with darktable's standard colour "
    "preset, not this one."
)

#: The next step each error banner gives (issue #255).
LOAD_FAILED_NEXT_STEP = "Choose another TIFF scan."
MEASURE_FAILED_NEXT_STEP = (
    "Check that the scan still opens and that the region lies inside it, "
    "then measure again."
)
TEMPLATE_MISSING_NEXT_STEP = (
    "Reinstall Lumenosity's converter tools to get it back, then save again."
)
SAVE_FAILED_NEXT_STEP = (
    "Check that the preset folder can be written and has free space, then "
    "save again."
)

#: The actions whose errors the banner keeps apart.
LOAD_ACTION = "load"
MEASURE_ACTION = "measure"
SAVE_ACTION = "save"

#: The result row before anything is measured.
NOT_MEASURED_TITLE = "Not measured yet"
NOT_MEASURED_SUBTITLE = "Measure a region to see the film base density"


def srgb_to_linear(value: float) -> float:
    """Convert an sRGB value (0-255) to a linear value (0.0-1.0)."""
    v = value / 255.0
    if v <= 0.04045:
        return v / 12.92
    return ((v + 0.055) / 1.055) ** 2.4




class CalibrationPage(Gtk.Box):
    """Calibration pane for measuring film base density."""

    def __init__(self, **kwargs):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=16, **kwargs)

        self._input_path = None
        self._preview_pixbuf = None
        self._measured_dmin = None

        self._build_ui()

    def _build_ui(self):
        # --- Header ---
        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        title_icon = Gtk.Image.new_from_icon_name("color-select-symbolic")
        title_icon.add_css_class("page-title-icon")
        title_icon.set_pixel_size(24)
        header.append(title_icon)
        title = Gtk.Label(label="Calibration")
        title.add_css_class("page-title")
        title.set_halign(Gtk.Align.START)
        header.append(title)

        # --- Errors (issue #255): top of the pane, under the header ---
        self._banner = kit.ErrorBanner(pane="Calibration")
        kit.add_pane_heading(self, header, self._banner)

        # --- Everything below the heading scrolls (issue #407) ---
        body = kit.create_pane_body()
        self.append(body)

        desc = Gtk.Label()
        desc.set_text(
            "Measure the film base density (Dmin) from a strip of unexposed "
            "film in your scan. This improves the darktable negadoctor "
            "colour accuracy."
        )
        desc.set_wrap(True)
        desc.add_css_class("dim-label")
        body.append(desc)

        # --- Input ---
        input_frame = Adw.PreferencesGroup(
            title="Scan File",
            description="A TIFF scan that shows a strip of unexposed film base.",
        )
        body.append(input_frame)

        self._input_row = kit.plain_row(
            title="No file selected",
            subtitle="Click to choose a TIFF scan with visible film base",
        )
        self._input_row.set_activatable(True)
        self._input_row.connect("activated", self._on_choose_input)
        input_frame.add(self._input_row)

        # --- Preview ---
        preview_frame = Adw.PreferencesGroup(
            title="Preview",
            description="A reduced view to find the unexposed film base.",
        )
        body.append(preview_frame)

        self._preview = Gtk.Picture()
        self._preview.set_size_request(400, 300)
        self._preview.set_hexpand(True)
        self._preview.set_valign(Gtk.Align.CENTER)
        preview_box = Gtk.Box()
        preview_box.append(self._preview)
        preview_frame.add(
            _wrap_in_row(preview_box, "Scan preview (reduced)")
        )

        # --- Region selection ---
        region_frame = Adw.PreferencesGroup(
            title="Film Base Region",
            description="Select the rectangular area of unexposed film base",
        )
        body.append(region_frame)

        # X coordinate
        self._x_spin = kit.leave_wheel_to_pane(
            Gtk.SpinButton.new_with_range(0, 10000, 1)
        )
        self._x_spin.set_value(0)
        x_row = _spin_row("X position", self._x_spin)
        region_frame.add(x_row)

        # Y coordinate
        self._y_spin = kit.leave_wheel_to_pane(
            Gtk.SpinButton.new_with_range(0, 10000, 1)
        )
        self._y_spin.set_value(0)
        y_row = _spin_row("Y position", self._y_spin)
        region_frame.add(y_row)

        # Width
        self._w_spin = kit.leave_wheel_to_pane(
            Gtk.SpinButton.new_with_range(1, 10000, 1)
        )
        self._w_spin.set_value(100)
        w_row = _spin_row("Width", self._w_spin)
        region_frame.add(w_row)

        # Height
        self._h_spin = kit.leave_wheel_to_pane(
            Gtk.SpinButton.new_with_range(1, 10000, 1)
        )
        self._h_spin.set_value(50)
        h_row = _spin_row("Height", self._h_spin)
        region_frame.add(h_row)

        # --- Measure button ---
        button_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        button_box.set_halign(Gtk.Align.CENTER)
        button_box.set_margin_top(8)
        body.append(button_box)

        self._measure_button = Gtk.Button(label="Measure Dmin")
        self._measure_button.add_css_class("suggested-action")
        self._measure_button.add_css_class("pill")
        self._measure_button.set_size_request(200, 48)
        self._measure_button.connect("clicked", self._on_measure)
        self._measure_button.set_sensitive(False)
        button_box.append(self._measure_button)

        # --- Results ---
        results_frame = Adw.PreferencesGroup(
            title="Measured Dmin",
            description="Linear film base density of the selected region.",
        )
        body.append(results_frame)
        self._results_frame = results_frame

        self._result_row = kit.plain_row(
            title=NOT_MEASURED_TITLE,
            subtitle=NOT_MEASURED_SUBTITLE,
        )
        self._result_row.set_activatable(False)
        results_frame.add(self._result_row)

        # --- Save preset ---
        save_frame = Adw.PreferencesGroup(
            title="Save as Preset",
            description="A negadoctor XMP preset for the darktable adapter.",
        )
        body.append(save_frame)

        self._save_button = Gtk.Button(label="Save darktable XMP preset")
        self._save_button.set_valign(Gtk.Align.CENTER)
        self._save_button.connect("clicked", self._on_save_preset)
        self._save_button.set_sensitive(False)
        save_row = Adw.ActionRow(title="Generate custom negadoctor preset")
        save_row.set_activatable(False)
        save_row.add_suffix(self._save_button)
        save_frame.add(save_row)

        self._preset_label = Gtk.Label(label="")
        self._preset_label.add_css_class("dim-label")
        self._preset_label.set_wrap(True)
        body.append(self._preset_label)

    def set_input_path(self, path):
        """Set the input file and generate a preview."""
        if not path or not Path(path).exists():
            return
        self._input_path = path
        self._input_row.set_title(Path(path).name)
        self._input_row.set_subtitle(path)
        self._measure_button.set_sensitive(True)

        # Generate preview and set spin ranges
        self._generate_preview(path)

    def _generate_preview(self, path):
        """Generate a preview thumbnail of the scan."""
        self._banner.clear(LOAD_ACTION)  # a new try: its last error is over
        try:
            from PIL import Image

            im = Image.open(path)
            width, height = im.size
            im.thumbnail((400, 300))
            temp_path = "/tmp/lumenosity_preview.png"
            im.save(temp_path, "PNG")
            im.close()

            pixbuf = GdkPixbuf.Pixbuf.new_from_file(temp_path)
            self._preview.set_pixbuf(pixbuf)

            # Set spin button ranges based on actual image size
            self._x_spin.set_range(0, width - 1)
            self._y_spin.set_range(0, height - 1)
            self._w_spin.set_range(1, width)
            self._h_spin.set_range(1, height)

            # Default region: center of image, 100x50
            self._x_spin.set_value(width // 3)
            self._y_spin.set_value(height // 3)
            self._w_spin.set_value(min(200, width // 4))
            self._h_spin.set_value(min(100, height // 8))
        except Exception as e:
            self._banner.show(
                f"Could not open {Path(path).name}: {e}",
                LOAD_FAILED_NEXT_STEP,
                action=LOAD_ACTION,
            )

    def _on_choose_input(self, row):
        """Ask for the calibration scan (issue #255)."""
        kit.choose_files(
            self,
            kit.OPEN,
            "Choose a scan TIFF",
            self._on_input_chosen,
            filters=[kit.file_filter("Image files", "*.tiff", "*.tif")],
        )

    def _on_input_chosen(self, files):
        """The file dialog's answer: the calibration scan."""
        self.set_input_path(files[0].get_path())

    def _on_measure(self, button):
        """Measure the film base density in the selected region."""
        if not self._input_path:
            return
        self._banner.clear(MEASURE_ACTION)  # a new try: its last error is over

        x = int(self._x_spin.get_value())
        y = int(self._y_spin.get_value())
        w = int(self._w_spin.get_value())
        h = int(self._h_spin.get_value())

        try:
            from PIL import Image

            im = Image.open(self._input_path).convert("RGB")
            # Clamp to image bounds
            max_x = min(x + w, im.width)
            max_y = min(y + h, im.height)
            region = im.crop((x, y, max_x, max_y))

            # Compute mean RGB
            pixels = list(region.getdata())
            if not pixels:
                self._measure_failed("the region is empty")
                return

            n = len(pixels)
            mean_r = sum(p[0] for p in pixels) / n
            mean_g = sum(p[1] for p in pixels) / n
            mean_b = sum(p[2] for p in pixels) / n

            # Convert to linear
            lin_r = srgb_to_linear(mean_r)
            lin_g = srgb_to_linear(mean_g)
            lin_b = srgb_to_linear(mean_b)

            self._measured_dmin = (lin_r, lin_g, lin_b)

            self._result_row.set_title(
                f"Dmin (linear): ({lin_r:.6f}, {lin_g:.6f}, {lin_b:.6f})"
            )
            self._result_row.set_subtitle(
                f"sRGB mean: ({mean_r:.1f}, {mean_g:.1f}, {mean_b:.1f}) "
                f"| Region: ({x},{y}) {w}×{h} | {n} pixels"
            )
            self._save_button.set_sensitive(True)
            im.close()
        except Exception as e:
            self._measure_failed(e)

    def _measure_failed(self, reason):
        """No new value: the banner says why, and no older one is left
        standing as if it were the answer (#255)."""
        self._measured_dmin = None
        self._save_button.set_sensitive(False)
        self._result_row.set_title(NOT_MEASURED_TITLE)
        self._result_row.set_subtitle(NOT_MEASURED_SUBTITLE)
        self._banner.show(
            f"Measurement failed: {reason}",
            MEASURE_FAILED_NEXT_STEP,
            action=MEASURE_ACTION,
        )

    def _on_save_preset(self, button):
        """Save the measured Dmin as a darktable XMP preset."""
        if not self._measured_dmin:
            return
        self._banner.clear(SAVE_ACTION)  # a new try: its last error is over
        self._preset_label.set_text("")

        lin_r, lin_g, lin_b = self._measured_dmin

        # Read the base XMP template: the converter tools' own, in the new
        # tools folder or else the old one (issue #420).
        template_path = app_dirs.find_tool(XMP_FOLDER / "negadoctor_color_base.xmp")

        if not template_path.exists():
            self._banner.show(
                f"The preset template is missing: {template_path}",
                TEMPLATE_MISSING_NEXT_STEP,
                action=SAVE_ACTION,
            )
            return

        # The measured preset is a new file, so it goes to the NEW tools
        # folder, whichever folder the template came from (issue #420).
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        output_path = app_dirs.tools_dir() / XMP_FOLDER / f"negadoctor_measured_{timestamp}.xmp"
        try:
            output_path.parent.mkdir(parents=True, exist_ok=True)
            # Splice the measured Dmin into negadoctor's darktable:params
            # (#218); success only once the written file reads back with it.
            r, g, b = save_measured_preset(
                template_path, output_path, (lin_r, lin_g, lin_b)
            )
        except (OSError, ValueError) as e:
            self._banner.show(
                f"Save failed: {e}", SAVE_FAILED_NEXT_STEP, action=SAVE_ACTION
            )
            return

        self._preset_label.set_text(
            f"Saved: {output_path}\n"
            f"Dmin: ({r:.6f}, {g:.6f}, {b:.6f})\n" + PRESET_SAVED_NOTE
        )
        kit.show_toast(self, "Preset saved")


def _wrap_in_row(widget: Gtk.Widget, title: str) -> Adw.ActionRow:
    """Wrap a widget in an Adw.ActionRow."""
    row = Adw.ActionRow(title=title)
    row.set_activatable(False)
    widget.set_valign(Gtk.Align.CENTER)
    row.add_suffix(widget)
    return row


def _spin_row(title: str, spin: Gtk.SpinButton) -> Adw.ActionRow:
    """Create an Adw.ActionRow with a spin button suffix."""
    row = Adw.ActionRow(title=title)
    row.set_activatable(False)
    spin.set_valign(Gtk.Align.CENTER)
    row.add_suffix(spin)
    return row
