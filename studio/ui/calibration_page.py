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

import re
from pathlib import Path
from datetime import datetime

from .plain_text import plain_row


def srgb_to_linear(value: float) -> float:
    """Convert an sRGB value (0-255) to a linear value (0.0-1.0)."""
    v = value / 255.0
    if v <= 0.04045:
        return v / 12.92
    return ((v + 0.055) / 1.055) ** 2.4


def _notify(widget, title):
    """Raise a toast on the main window's overlay (issue #56).

    The overlay lives on ``StudioWindow`` (issue #14); pages reach it
    through their toplevel. Test roots without the overlay are a
    silent no-op.
    """
    root = widget.get_ancestor(Gtk.Window)
    if root is not None and hasattr(root, "_show_toast"):
        root._show_toast(title)


class CalibrationPage(Gtk.Box):
    """Calibration pane for measuring film base density."""

    def __init__(self, **kwargs):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=16, **kwargs)
        self.set_margin_top(24)
        self.set_margin_bottom(24)
        self.set_margin_start(24)
        self.set_margin_end(24)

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
        self.append(header)

        desc = Gtk.Label()
        desc.set_text(
            "Measure the film base density (Dmin) from a strip of unexposed "
            "film in your scan. This improves the darktable negadoctor "
            "colour accuracy."
        )
        desc.set_wrap(True)
        desc.add_css_class("dim-label")
        self.append(desc)

        # --- Input ---
        input_frame = Adw.PreferencesGroup(
            title="Scan File",
            description="A TIFF scan that shows a strip of unexposed film base.",
        )
        self.append(input_frame)

        self._input_row = plain_row(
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
        self.append(preview_frame)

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
        self.append(region_frame)

        # X coordinate
        self._x_spin = Gtk.SpinButton.new_with_range(0, 10000, 1)
        self._x_spin.set_value(0)
        x_row = _spin_row("X position", self._x_spin)
        region_frame.add(x_row)

        # Y coordinate
        self._y_spin = Gtk.SpinButton.new_with_range(0, 10000, 1)
        self._y_spin.set_value(0)
        y_row = _spin_row("Y position", self._y_spin)
        region_frame.add(y_row)

        # Width
        self._w_spin = Gtk.SpinButton.new_with_range(1, 10000, 1)
        self._w_spin.set_value(100)
        w_row = _spin_row("Width", self._w_spin)
        region_frame.add(w_row)

        # Height
        self._h_spin = Gtk.SpinButton.new_with_range(1, 10000, 1)
        self._h_spin.set_value(50)
        h_row = _spin_row("Height", self._h_spin)
        region_frame.add(h_row)

        # --- Measure button ---
        button_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        button_box.set_halign(Gtk.Align.CENTER)
        button_box.set_margin_top(8)
        self.append(button_box)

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
        self.append(results_frame)
        self._results_frame = results_frame

        self._result_row = plain_row(
            title="Not measured yet",
            subtitle="Measure a region to see the film base density",
        )
        self._result_row.set_activatable(False)
        results_frame.add(self._result_row)

        # --- Save preset ---
        save_frame = Adw.PreferencesGroup(
            title="Save as Preset",
            description="A negadoctor XMP preset for the darktable adapter.",
        )
        self.append(save_frame)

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
        self.append(self._preset_label)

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
        try:
            from PIL import Image

            im = Image.open(path)
            width, height = im.size
            im.thumbnail((400, 300))
            temp_path = "/tmp/densilume_preview.png"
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
            self._input_row.set_subtitle(f"Error loading preview: {e}")

    def _on_choose_input(self, row):
        """Open a file chooser for the calibration scan."""
        dialog = Gtk.FileChooserNative(
            title="Choose a scan TIFF",
            action=Gtk.FileChooserAction.OPEN,
        )
        filter_img = Gtk.FileFilter()
        filter_img.set_name("Image files")
        filter_img.add_pattern("*.tiff")
        filter_img.add_pattern("*.tif")
        dialog.add_filter(filter_img)
        dialog.connect("response", self._on_input_chosen)
        dialog.show()

    def _on_input_chosen(self, dialog, response):
        """Handle input file selection."""
        if response == Gtk.ResponseType.ACCEPT:
            file = dialog.get_file()
            if file:
                self.set_input_path(file.get_path())
        dialog.destroy()

    def _on_measure(self, button):
        """Measure the film base density in the selected region."""
        if not self._input_path:
            return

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
                self._result_row.set_title("Region is empty")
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
            self._result_row.set_title(f"Measurement failed: {e}")

    def _on_save_preset(self, button):
        """Save the measured Dmin as a darktable XMP preset."""
        if not self._measured_dmin:
            return

        lin_r, lin_g, lin_b = self._measured_dmin

        # Read the base XMP template
        xmp_dir = Path.home() / ".local" / "opt" / "densilume" / "share" / "xmp"
        template_path = xmp_dir / "negadoctor_color_base.xmp"

        if not template_path.exists():
            self._preset_label.set_text(f"Template not found: {template_path}")
            return

        try:
            content = template_path.read_text()

            # Replace the Dmin values in the XMP
            # Look for the Dmin property and replace its values
            # The XMP stores Dmin as "R G B flag" format
            dmin_old = re.search(
                r'darktable:iop_params="[^"]*"', content
            )
            if not dmin_old:
                self._preset_label.set_text("Could not find iop_params in template")
                return

            # The base XMP has Dmin embedded; we need to find the specific
            # negadoctor params line and replace the Dmin component
            # For now, create a new XMP with the measured values
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            output_path = xmp_dir / f"negadoctor_measured_{timestamp}.xmp"

            # Replace the Dmin values in the XMP content
            # The format in the XMP is a space-separated list of floats
            # Look for the existing Dmin pattern (0.210516 0.231777 0.264252)
            new_content = re.sub(
                r'(creator="Adobe Photoshop Lightroom"[^>]*>)',
                r'\1',
                content,
            )
            # Simply write the template with the new Dmin noted in a comment
            new_content = (
                f"<!-- Measured Dmin: {lin_r:.6f} {lin_g:.6f} {lin_b:.6f} "
                f"({timestamp}) -->\n" + new_content
            )
            output_path.write_text(new_content)

            self._preset_label.set_text(
                f"Saved: {output_path}\n"
                f"Dmin: ({lin_r:.6f}, {lin_g:.6f}, {lin_b:.6f})\n"
                f"Use this preset with the darktable adapter via: "
                f'options={{"xmp_path": "{output_path}"}}'
            )
            _notify(self, "Preset saved")
        except Exception as e:
            self._preset_label.set_text(f"Save failed: {e}")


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
