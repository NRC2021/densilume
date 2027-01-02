"""Compare pane — side-by-side comparison of converter outputs.

Receives the results dict produced by the Convert pane, renders a
thumbnail preview for every output file in a responsive grid, and
shows per-output stats (dimensions, format, mean RGB). Clicking an
output selects it for export; get_selected_output() reports the
current selection to other panes.
"""

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, Gtk, Gdk, GdkPixbuf, GLib

import os
import tempfile
import threading
from pathlib import Path

from PIL import Image

from . import kit


# Thumbnails must fit inside this box; aspect ratio is preserved.
THUMB_MAX_WIDTH = 300
THUMB_MAX_HEIGHT = 400

# Visual state for the card the user selected for export lives in
# studio/ui/style.css (`.compare-card-selected`, issue #56's shared
# stylesheet).

EMPTY_DESCRIPTION = (
    "Run a conversion in Develop › Convert, and the outputs "
    "will appear here for comparison."
)


class ComparePage(Gtk.Box):
    """Compare pane with a responsive grid of output thumbnails."""

    def __init__(self, **kwargs):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=16, **kwargs)
        self.set_margin_top(24)
        self.set_margin_bottom(24)
        self.set_margin_start(24)
        self.set_margin_end(24)

        self._results = {}
        self._selected_output = None
        self._card_widgets = {}
        # Bumped on every set_results() so stale thumbnail callbacks
        # from a previous result set are ignored.
        self._results_token = 0

        self._build_ui()

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def set_results(self, results):
        """Replace the displayed outputs with a new results dict.

        The expected shape matches the Convert pane's results:
        ``{adapter_name: {"status", "outputs", "stats", ...}}``.
        The first available output is auto-selected so the Export
        pane always has a default choice. A result set with no output
        clears the selection and says so to the selection callback, so
        Export never keeps offering an earlier conversion's positive
        (issue #288).
        """
        self._results = results or {}
        self._results_token += 1
        self._selected_output = None
        self._edit_output_button.set_sensitive(False)
        self._clear_flow_box()

        entries = []  # (adapter_name, output_path, stats)
        failed_adapters = []
        for adapter_name, info in self._results.items():
            if not isinstance(info, dict):
                continue
            outputs = info.get("outputs") or []
            if info.get("status") == "pass" and outputs:
                stats_map = info.get("stats") or {}
                for output_path in outputs:
                    entries.append(
                        (adapter_name, output_path, stats_map.get(output_path) or {})
                    )
            else:
                failed_adapters.append(adapter_name)

        if not entries:
            if self._results:
                self._status_page.set_description(
                    "The conversion produced no output files to compare."
                )
            else:
                self._status_page.set_description(EMPTY_DESCRIPTION)
            self._summary_label.set_text("")
            self._selection_label.set_text("")
            self._stack.set_visible_child_name("empty")
            self._notify_selection(None)
            return

        for adapter_name, output_path, stats in entries:
            child = self._build_output_card(adapter_name, output_path, stats)
            self._flow_box.append(child)

        self._update_summary_label(len(entries), failed_adapters)
        self._stack.set_visible_child_name("results")

        # Auto-select the first output so Export always has a default.
        self._select_output(entries[0][1])

    def get_selected_output(self):
        """Return the path of the currently selected output, or None."""
        return self._selected_output

    # ------------------------------------------------------------------
    # UI construction
    # ------------------------------------------------------------------

    def _build_ui(self):
        """Construct the page layout: title, empty state, results grid."""
        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        title_icon = Gtk.Image.new_from_icon_name("zoom-fit-best-symbolic")
        title_icon.add_css_class("page-title-icon")
        title_icon.set_pixel_size(24)
        header.append(title_icon)
        title = Gtk.Label(label="Compare")
        title.add_css_class("page-title")
        title.set_halign(Gtk.Align.START)
        title.set_hexpand(True)
        header.append(title)

        # "Open in Develop" (issue #75; named for its new home in #257,
        # River R1): sensitive only while an output is selected for export.
        self._edit_output_button = Gtk.Button(label=kit.OPEN_IN_DEVELOP_LABEL)
        self._edit_output_button.set_tooltip_text(
            "Open the selected output in Develop to edit it"
        )
        self._edit_output_button.set_sensitive(False)
        self._edit_output_button.connect("clicked", self._on_edit_selected_output)
        header.append(self._edit_output_button)
        self.append(header)

        # --- Stack: empty state vs. results grid ---
        self._stack = Gtk.Stack()
        self._stack.set_vexpand(True)
        self._stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.append(self._stack)

        self._status_page = Adw.StatusPage(
            icon_name="zoom-fit-best-symbolic",
            title="No results yet",
            description=EMPTY_DESCRIPTION,
        )
        self._stack.add_named(self._status_page, "empty")

        results_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)

        self._summary_label = Gtk.Label()
        self._summary_label.set_halign(Gtk.Align.START)
        self._summary_label.add_css_class("dim-label")
        results_box.append(self._summary_label)

        self._selection_label = Gtk.Label()
        self._selection_label.set_halign(Gtk.Align.START)
        results_box.append(self._selection_label)

        scrolled = Gtk.ScrolledWindow()
        scrolled.set_vexpand(True)
        scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        results_box.append(scrolled)

        self._flow_box = Gtk.FlowBox()
        self._flow_box.set_homogeneous(True)
        self._flow_box.set_min_children_per_line(1)
        self._flow_box.set_max_children_per_line(4)
        self._flow_box.set_column_spacing(12)
        self._flow_box.set_row_spacing(12)
        self._flow_box.set_selection_mode(Gtk.SelectionMode.NONE)
        scrolled.set_child(self._flow_box)

        self._stack.add_named(results_box, "results")
        self._stack.set_visible_child_name("empty")

    def _build_output_card(self, adapter_name, output_path, stats):
        """Build one FlowBox child: preview thumbnail plus stats card.

        The thumbnail is generated in a background thread; a
        placeholder label is shown until the preview is ready.
        """
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        card.add_css_class("card")

        inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        inner.set_margin_top(10)
        inner.set_margin_bottom(10)
        inner.set_margin_start(10)
        inner.set_margin_end(10)
        card.append(inner)

        # --- Header: adapter name + selection indicator ---
        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        name_label = Gtk.Label()
        name_label.set_markup(
            f"<b>{GLib.markup_escape_text(adapter_name)}</b>"
        )
        name_label.set_halign(Gtk.Align.START)
        name_label.set_hexpand(True)
        header.append(name_label)

        check_icon = Gtk.Image.new_from_icon_name("object-select-symbolic")
        check_icon.set_opacity(0.0)
        header.append(check_icon)
        inner.append(header)

        # --- Preview: picture with an overlaid status label ---
        picture = Gtk.Picture()
        picture.set_size_request(THUMB_MAX_WIDTH, THUMB_MAX_HEIGHT)
        picture.set_can_shrink(True)
        if hasattr(picture, "set_content_fit"):
            picture.set_content_fit(Gtk.ContentFit.CONTAIN)

        placeholder_label = Gtk.Label(label="Loading preview…")
        placeholder_label.add_css_class("dim-label")
        placeholder_label.set_halign(Gtk.Align.CENTER)
        placeholder_label.set_valign(Gtk.Align.CENTER)

        overlay = Gtk.Overlay()
        overlay.set_child(picture)
        overlay.add_overlay(placeholder_label)
        inner.append(overlay)

        # --- File name ---
        file_label = Gtk.Label(label=Path(output_path).name)
        file_label.set_halign(Gtk.Align.START)
        file_label.set_wrap(True)
        file_label.add_css_class("dim-label")
        inner.append(file_label)

        # --- Stats ---
        for text in self._format_stats(stats):
            stat_label = Gtk.Label(label=text)
            stat_label.set_halign(Gtk.Align.START)
            inner.append(stat_label)

        # --- Click to select ---
        click = Gtk.GestureClick()
        click.connect("released", self._on_card_clicked, output_path)
        card.add_controller(click)

        self._card_widgets[output_path] = {
            "card": card,
            "check_icon": check_icon,
            "adapter_name": adapter_name,
        }
        self._start_thumbnail(output_path, picture, placeholder_label)

        child = Gtk.FlowBoxChild()
        child.set_child(card)
        return child

    # ------------------------------------------------------------------
    # Selection
    # ------------------------------------------------------------------

    def _on_edit_selected_output(self, _button):
        """Send the selected output to the Edit pane (issue #75)."""
        path = self.get_selected_output()
        if not path:
            return
        root = self.get_ancestor(Gtk.Window)
        if root and hasattr(root, "open_in_edit"):
            root.open_in_edit([path])

    def _on_card_clicked(self, gesture, n_press, x, y, output_path):
        """Toggle selection when an output card is clicked."""
        if self._selected_output == output_path:
            self._select_output(None)
        else:
            self._select_output(output_path)

    def _select_output(self, output_path):
        """Store the selection and refresh the visual state of all cards."""
        self._selected_output = output_path
        self._update_selection_ui()
        self._notify_selection(output_path)

    def _notify_selection(self, output_path):
        """Tell the window (and so Export) what is selected; None = nothing."""
        if hasattr(self, "selection_callback") and self.selection_callback:
            self.selection_callback(output_path)

    def _update_selection_ui(self):
        """Apply the selected style and update the selection label."""
        self._edit_output_button.set_sensitive(self._selected_output is not None)
        for path, widgets in self._card_widgets.items():
            selected = path == self._selected_output
            card = widgets["card"]
            if selected:
                if "compare-card-selected" not in card.get_css_classes():
                    card.add_css_class("compare-card-selected")
            else:
                card.remove_css_class("compare-card-selected")
            widgets["check_icon"].set_opacity(1.0 if selected else 0.0)

        if self._selected_output:
            adapter_name = self._card_widgets.get(self._selected_output, {}).get(
                "adapter_name", ""
            )
            file_name = Path(self._selected_output).name
            if adapter_name:
                selected_text = (
                    f"Selected for export: <b>{GLib.markup_escape_text(file_name)}</b>"
                    f" ({GLib.markup_escape_text(adapter_name)})"
                )
            else:
                selected_text = (
                    f"Selected for export: <b>{GLib.markup_escape_text(file_name)}</b>"
                )
            self._selection_label.set_markup(selected_text)
        else:
            self._selection_label.set_text("Click an output to select it for export.")

    # ------------------------------------------------------------------
    # Thumbnails
    # ------------------------------------------------------------------

    def _start_thumbnail(self, output_path, picture, placeholder_label):
        """Generate the thumbnail in a background thread."""
        token = self._results_token

        def worker():
            pixbuf = self._render_thumbnail(output_path)
            GLib.idle_add(
                self._apply_thumbnail, token, picture, placeholder_label, pixbuf
            )

        thread = threading.Thread(target=worker, daemon=True)
        thread.start()

    def _render_thumbnail(self, output_path):
        """Render a thumbnail pixbuf for an output file, or None on failure.

        The preview fits within THUMB_MAX_WIDTH x THUMB_MAX_HEIGHT
        with the aspect ratio preserved.
        """
        try:
            try:
                resample = Image.Resampling.LANCZOS
            except AttributeError:  # Pillow < 9.1
                resample = Image.LANCZOS

            with Image.open(output_path) as image:
                image.thumbnail((THUMB_MAX_WIDTH, THUMB_MAX_HEIGHT), resample)
                if image.mode not in ("RGB", "RGBA"):
                    image = image.convert("RGBA")

                # Round-trip through a temp PNG so the pixbuf owns its
                # pixels without any Python-side buffer lifetime issues.
                fd, tmp_path = tempfile.mkstemp(suffix=".png")
                try:
                    os.close(fd)
                    image.save(tmp_path, format="PNG")
                    return GdkPixbuf.Pixbuf.new_from_file(tmp_path)
                finally:
                    os.unlink(tmp_path)
        except Exception:
            return None

    def _apply_thumbnail(self, token, picture, placeholder_label, pixbuf):
        """Show the generated thumbnail, unless results have changed."""
        if token != self._results_token:
            return False
        if pixbuf is not None:
            texture = Gdk.Texture.new_for_pixbuf(pixbuf)
            picture.set_paintable(texture)
            placeholder_label.set_visible(False)
        else:
            placeholder_label.set_text("Preview unavailable")
            placeholder_label.set_visible(True)
        return False

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _clear_flow_box(self):
        """Remove all cards and forget the previous selection state."""
        child = self._flow_box.get_first_child()
        while child is not None:
            next_child = child.get_next_sibling()
            self._flow_box.remove(child)
            child = next_child
        self._card_widgets = {}

    def _format_stats(self, stats):
        """Format the per-output stats as human-readable label texts."""
        size = stats.get("size")
        if isinstance(size, (list, tuple)) and len(size) == 2:
            dimensions_text = f"{size[0]} × {size[1]} px"
        else:
            dimensions_text = "Dimensions unknown"

        file_format = stats.get("format") or "—"
        color_mode = stats.get("mode") or ""
        format_text = (
            f"{file_format} · {color_mode}" if color_mode else str(file_format)
        )

        mean_rgb = stats.get("mean_rgb")
        if isinstance(mean_rgb, (list, tuple)) and len(mean_rgb) == 3:
            mean_text = "Mean RGB: {:.1f}, {:.1f}, {:.1f}".format(*mean_rgb)
        else:
            mean_text = "Mean RGB unknown"

        return [dimensions_text, format_text, mean_text]

    def _update_summary_label(self, output_count, failed_adapters):
        """Summarize how many outputs and adapters are being shown."""
        adapter_names = {
            widgets["adapter_name"] for widgets in self._card_widgets.values()
        }
        adapter_count = len(adapter_names)

        summary = f"{output_count} output"
        if output_count != 1:
            summary += "s"
        summary += f" from {adapter_count} adapter"
        if adapter_count != 1:
            summary += "s"
        if failed_adapters:
            summary += f" · {len(failed_adapters)} adapter"
            if len(failed_adapters) != 1:
                summary += "s"
            summary += " failed or produced no output"
        self._summary_label.set_text(summary)
