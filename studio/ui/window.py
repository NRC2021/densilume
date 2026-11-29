"""Main window for Pickle Negatives Studio.

GTK4/libadwaita shell with sidebar navigation and a Gtk.Stack for
content pages. Each page is a placeholder in the P2 phase; content
will be filled in subsequent phases.
"""

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, Gtk, Gio, GLib

from pathlib import Path


# Page definitions: (id, title, icon_name, subtitle)
PAGES = [
    ("scan", "Scan", "scanner", "Acquire from the Epson V550 (8-bit)"),
    ("library", "Library", "folder-pictures", "Browse and organize scans"),
    ("convert", "Convert", "preferences-color-symbolic", "Run converter adapters"),
    ("compare", "Compare", "zoom-fit-best", "Side-by-side output comparison"),
    ("export", "Export", "document-save", "Archive with manifests"),
    ("queue", "Queue", "content-view-list", "Batch processing"),
    ("calibration", "Calibration", "colorimeter", "Film base / Dmin / presets"),
]


class StudioWindow(Adw.ApplicationWindow):
    """Main application window with sidebar navigation and content stack."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.set_title("Pickle Negatives Studio")
        self.set_default_size(1200, 800)

        self._build_ui()

    def _build_ui(self):
        """Construct the window layout."""
        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.set_content(root)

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

        for page_id, title, icon, subtitle in PAGES:
            page = self._build_placeholder_page(page_id, title, subtitle)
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
        self._list_box.set_size_request(220, -1)
        self._list_box.add_css_class("navigation-sidebar")
        self._list_box.set_vexpand(True)

        self._nav_rows = {}
        for page_id, title, icon, subtitle in PAGES:
            row = self._build_nav_row(title, icon)
            self._list_box.append(row)
            self._nav_rows[page_id] = row

        # Select the first page by default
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

    def _build_placeholder_page(self, page_id: str, title: str, subtitle: str) -> Gtk.Box:
        """Build a placeholder page for the initial shell.

        Each page shows the section title and a note about what will
        be implemented in future phases. Filled in during P3+.
        """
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

        subtitle_label = Gtk.Label()
        subtitle_label.set_text(subtitle)
        subtitle_label.set_wrap(True)
        subtitle_label.add_css_class("dim-label")
        page.append(subtitle_label)

        note = Gtk.Label()
        note.set_text("Placeholder — this section will be implemented in a subsequent phase.")
        note.set_wrap(True)
        note.add_css_class("dim-label")
        page.append(note)

        return page

    def _on_nav_selected(self, list_box, row):
        """Handle sidebar navigation selection."""
        if row is None:
            return
        # Find the page ID for this row
        for page_id, nav_row in self._nav_rows.items():
            if nav_row is row:
                self._stack.set_visible_child_name(page_id)
                break
