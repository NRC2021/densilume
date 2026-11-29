"""Main window for Pickle Negatives Studio.

GTK4/libadwaita shell with sidebar navigation and a Gtk.Stack for
content pages. Scan, Convert, and Export pages are functional;
Compare is wired to accept results; other pages are placeholders.
"""

from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, Gtk, Gio, GLib

from .scan_page import ScanPage
from .convert_page import ConvertPage
from .export_page import ExportPage
from .calibration_page import CalibrationPage
from .library_page import LibraryPage
from .queue_page import QueuePage
from .compare_page import ComparePage
from ..settings import Settings


# Page definitions: (id, title, icon_name)
PAGES = [
    ("scan", "Scan", "scanner"),
    ("library", "Library", "folder-pictures"),
    ("convert", "Convert", "preferences-color-symbolic"),
    ("compare", "Compare", "zoom-fit-best"),
    ("export", "Export", "document-save"),
    ("queue", "Queue", "content-view-list"),
    ("calibration", "Calibration", "colorimeter"),
]


class StudioWindow(Adw.ApplicationWindow):
    """Main application window with sidebar navigation and content stack."""

    def __init__(self, settings=None, **kwargs):
        super().__init__(**kwargs)
        self.set_title("Pickle Negatives Studio")
        self.set_default_size(1200, 800)

        # User settings (issue #3): load once, share with every page.
        self.settings = settings if settings is not None else Settings()

        self._pages = {}
        self._last_scan_path = None
        self._last_convert_results = None
        self._build_ui()

    def _build_ui(self):
        """Construct the window layout."""
        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)

        # A ToastOverlay hosts the layout so the window can raise
        # non-intrusive notifications, e.g. when "Open With" delivers
        # files the workflow cannot use (issue #14).
        self._toast_overlay = Adw.ToastOverlay()
        self._toast_overlay.set_child(root)
        self.set_content(self._toast_overlay)

        header = self._build_header()
        root.append(header)

        body = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        root.append(body)

        sidebar = self._build_sidebar()
        body.append(sidebar)

        self._stack = Gtk.Stack()
        self._stack.set_vexpand(True)
        self._stack.set_hexpand(True)
        self._stack.set_transition_type(Gtk.StackTransitionType.SLIDE_LEFT_RIGHT)
        body.append(self._stack)

        for page_id, title, icon in PAGES:
            page = self._build_page(page_id, title)
            self._stack.add_named(page, page_id)

        self._list_box.connect("row-selected", self._on_nav_selected)

    def _build_header(self) -> Adw.HeaderBar:
        """Build the header bar with menu."""
        header = Adw.HeaderBar()

        menu_button = Gtk.MenuButton()
        menu_button.set_icon_name("open-menu-symbolic")
        menu_button.set_tooltip_text("Main menu")

        menu_model = Gio.Menu()
        section = Gio.Menu()
        section.append("About", "app.about")
        menu_model.append_section(None, section)
        section_quit = Gio.Menu()
        section_quit.append("Quit", "app.quit")
        menu_model.append_section(None, section_quit)

        menu_button.set_menu_model(menu_model)
        header.pack_end(menu_button)

        return header

    def _build_sidebar(self) -> Gtk.ListBox:
        """Build the navigation sidebar."""
        self._list_box = Gtk.ListBox()
        self._list_box.set_size_request(200, -1)
        self._list_box.add_css_class("navigation-sidebar")
        self._list_box.set_vexpand(True)

        self._nav_rows = {}
        for page_id, title, icon in PAGES:
            row = self._build_nav_row(title, icon)
            self._list_box.append(row)
            self._nav_rows[page_id] = row

        self._list_box.select_row(self._nav_rows["scan"])

        return self._list_box

    def _build_nav_row(self, title: str, icon_name: str) -> Gtk.ListBoxRow:
        """Build a single navigation row for the sidebar."""
        row = Gtk.ListBoxRow()
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        box.set_margin_top(8)
        box.set_margin_bottom(8)
        box.set_margin_start(12)
        box.set_margin_end(12)

        icon = Gtk.Image.new_from_icon_name(icon_name)
        icon.set_pixel_size(20)
        box.append(icon)

        label = Gtk.Label(label=title, halign=Gtk.Align.START, hexpand=True)
        box.append(label)

        row.set_child(box)
        return row

    def _build_page(self, page_id: str, title: str) -> Gtk.Widget:
        """Build a content page — real pages for functional panes, placeholders for the rest."""
        settings = self.settings
        if page_id == "scan":
            page = ScanPage(settings=settings)
        elif page_id == "convert":
            page = ConvertPage(settings=settings)
        elif page_id == "export":
            page = ExportPage(settings=settings)
        elif page_id == "calibration":
            page = CalibrationPage()
        elif page_id == "library":
            page = LibraryPage(settings=settings)
        elif page_id == "queue":
            page = QueuePage(settings=settings)
        elif page_id == "compare":
            page = ComparePage()
        else:
            page = self._build_placeholder_page(title, page_id)

        self._pages[page_id] = page
        return page

    def _build_placeholder_page(self, title: str, page_id: str) -> Gtk.Box:
        """Build a placeholder for pages not yet implemented."""
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        page.set_margin_top(24)
        page.set_margin_bottom(24)
        page.set_margin_start(24)
        page.set_margin_end(24)
        page.set_valign(Gtk.Align.CENTER)
        page.set_halign(Gtk.Align.CENTER)

        title_label = Gtk.Label()
        title_label.set_markup(f"<span size='xx-large' weight='bold'>{title}</span>")
        page.append(title_label)

        note = Gtk.Label()
        note.set_text("This section will be implemented in a subsequent phase.")
        note.add_css_class("dim-label")
        page.append(note)

        return page

    def _on_nav_selected(self, list_box, row):
        """Handle sidebar navigation selection."""
        if row is None:
            return
        for page_id, nav_row in self._nav_rows.items():
            if nav_row is row:
                self._stack.set_visible_child_name(page_id)
                break

    # --- Cross-page communication ---

    def on_scan_complete(self, scan_path):
        """Called by ScanPage — feeds the Convert page and remembers the path."""
        self._last_scan_path = scan_path
        convert_page = self._pages.get("convert")
        if convert_page and isinstance(convert_page, ConvertPage):
            convert_page.set_input_path(scan_path)

    def on_convert_complete(self, results):
        """Called by ConvertPage — feeds the Compare and Export pages."""
        self._last_convert_results = results
        compare_page = self._pages.get("compare")
        if compare_page and hasattr(compare_page, "set_results"):
            compare_page.set_results(results)
            # Register the selection callback so Export gets updated
            compare_page.selection_callback = self.on_compare_selection_changed

    def on_compare_selection_changed(self, selected_path):
        """Called by ComparePage when the user picks an output — feeds Export."""
        export_page = self._pages.get("export")
        if export_page and isinstance(export_page, ExportPage):
            export_page.set_export_data(
                original_path=self._last_scan_path,
                selected_output=selected_path,
                adapter_results=self._last_convert_results,
            )

    def handle_opened_files(self, paths):
        """Route files opened via the file manager ("Open With").

        TIFF files only. A single TIFF feeds the Convert page (same path
        as a completed scan, so Export has the original); several TIFFs
        feed the Queue page. Files that are not TIFFs are skipped with
        a toast explaining why (issue #14). Returns the number of files
        routed.
        """
        tiffs = [p for p in paths if Path(p).suffix.lower() in (".tif", ".tiff")]
        skipped = len(paths) - len(tiffs)
        if skipped:
            if skipped > 1:
                title = (
                    f"{skipped} files skipped — "
                    "only .tif/.tiff scans can be opened"
                )
            else:
                title = "Not a TIFF scan — only .tif/.tiff files can be opened"
            self._show_toast(title)

        if not tiffs:
            return 0

        if len(tiffs) == 1:
            path = tiffs[0]
            self._last_scan_path = path
            self._pages["convert"].set_input_path(path)
            self._list_box.select_row(self._nav_rows["convert"])
        else:
            for path in tiffs:
                self._pages["queue"]._add_to_queue(path)
            self._list_box.select_row(self._nav_rows["queue"])
        return len(tiffs)

    def _show_toast(self, title):
        """Raise a brief, non-intrusive notification over the content."""
        toast = Adw.Toast(title=title)
        toast.set_timeout(5)
        self._toast_overlay.add_toast(toast)
