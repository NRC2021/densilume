"""Library pane — browse scan files and select them for conversion.

Shows a directory listing of image files with thumbnails in a grid.
Clicking a file sends it to the Convert pane.
"""

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, Gtk, GdkPixbuf, GLib

import os
import tempfile
import threading
from pathlib import Path

from .. import recipe
from . import kit

# File extensions to show in the library
SCAN_EXTENSIONS = {".tiff", ".tif", ".ppm", ".jpg", ".jpeg", ".png"}

# Thumbnail size
THUMB_WIDTH = 200
THUMB_HEIGHT = 150

#: The error banner's next step when the folder cannot be listed (#255).
FOLDER_FAILED_NEXT_STEP = (
    "Choose another folder below, or connect the drive it is on and click "
    "Refresh."
)


class LibraryPage(Gtk.Box):
    """Library pane for browsing and selecting scan files."""

    def __init__(self, settings=None, **kwargs):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=16, **kwargs)
        self.set_margin_top(24)
        self.set_margin_bottom(24)
        self.set_margin_start(24)
        self.set_margin_end(24)

        self._settings = settings
        self._current_dir = os.path.expanduser("~/Pictures")
        # Restore the last browsed directory (issue #3).
        if self._settings is not None:
            saved = self._settings.get("library_dir")
            if saved and os.path.isdir(str(saved)):
                self._current_dir = str(saved)
        self._build_ui()
        self._refresh_listing(at_startup=True)

    def _build_ui(self):
        # --- Header ---
        header_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        self.append(header_box)

        title_icon = Gtk.Image.new_from_icon_name("folder-pictures-symbolic")
        title_icon.add_css_class("page-title-icon")
        title_icon.set_pixel_size(24)
        header_box.append(title_icon)

        title = Gtk.Label(label="Library")
        title.add_css_class("page-title")
        title.set_halign(Gtk.Align.START)
        title.set_hexpand(True)
        header_box.append(title)

        refresh_button = Gtk.Button(label="Refresh")
        refresh_button.set_tooltip_text("Rescan the directory for new files")
        refresh_button.connect("clicked", lambda *_: self._refresh_listing())
        header_box.append(refresh_button)

        # "Open in Develop" (issue #75; named for its new home in #257,
        # River R1): beside Refresh, sensitive only while a file is
        # selected. Double-click still goes to Convert.
        self._open_edit_button = Gtk.Button(label=kit.OPEN_IN_DEVELOP_LABEL)
        self._open_edit_button.set_tooltip_text(
            "Open the selected file in Develop to edit it"
        )
        self._open_edit_button.set_sensitive(False)
        self._open_edit_button.connect("clicked", self._on_open_in_edit)
        header_box.append(self._open_edit_button)

        # --- Errors (issue #255): top of the pane, under the header ---
        self._banner = kit.ErrorBanner(pane="Library")
        self.append(self._banner)

        # --- Directory bar ---
        dir_frame = Adw.PreferencesGroup(
            title="Scan Directory",
            description="Thumbnails are generated read-only — files are never modified.",
        )
        self.append(dir_frame)

        self._dir_row = kit.plain_row(
            title=self._current_dir,
            subtitle="Click to choose a different directory",
        )
        self._dir_row.set_activatable(True)
        self._dir_row.connect("activated", self._on_choose_dir)
        dir_frame.add(self._dir_row)

        # --- File count ---
        self._count_label = Gtk.Label(label="")
        self._count_label.add_css_class("dim-label")
        self._count_label.set_halign(Gtk.Align.START)
        self.append(self._count_label)

        # --- Scrollable file grid, with a friendly empty state ---
        self._stack = Gtk.Stack()
        self._stack.set_vexpand(True)
        self._stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)

        self._empty_page = Adw.StatusPage(
            icon_name="folder-open-symbolic",
            title="No scans here yet",
            description=(
                "Choose a folder above — thumbnails of your scans "
                "appear here, ready to convert in Develop."
            ),
        )
        self._stack.add_named(self._empty_page, "empty")

        scrolled = Gtk.ScrolledWindow()
        scrolled.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        self._stack.add_named(scrolled, "grid")
        self.append(self._stack)

        self._flow_box = Gtk.FlowBox()
        self._flow_box.set_valign(Gtk.Align.START)
        self._flow_box.set_homogeneous(True)
        self._flow_box.set_min_children_per_line(3)
        self._flow_box.set_max_children_per_line(6)
        self._flow_box.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self._flow_box.connect("child-activated", self._on_file_activated)
        self._flow_box.connect(
            "selected-children-changed", self._on_selection_changed
        )
        scrolled.set_child(self._flow_box)
        self._stack.set_visible_child_name("empty")

        # --- Status ---
        self._status_label = Gtk.Label(label="")
        self._status_label.add_css_class("dim-label")
        self._status_label.set_wrap(True)
        self.append(self._status_label)

    def _on_choose_dir(self, row):
        """Ask for the folder to browse (issue #255)."""
        saved = self._settings.get("library_dir") if self._settings is not None else None
        kit.choose_files(
            self,
            kit.SELECT_FOLDER,
            "Choose scan directory",
            self._on_dir_chosen,
            folder=saved,
        )

    def _on_dir_chosen(self, files):
        """The folder dialog's answer: the folder to browse."""
        path = files[0].get_path()
        if path:
            self._current_dir = path
            self._dir_row.set_title(self._current_dir)
            if self._settings is not None:
                self._settings.set("library_dir", str(self._current_dir))
            self._refresh_listing()

    def _refresh_listing(self, at_startup=False):
        """Scan the current directory for image files and populate the grid.

        ``at_startup`` is the first listing, before the person has asked
        for anything: a missing folder (a new account may have no
        ``~/Pictures``) is then a plain note, not an error.
        """
        self._banner.clear()  # a new try: the last error no longer applies
        # Clear existing entries
        child = self._flow_box.get_first_child()
        while child is not None:
            next_child = child.get_next_sibling()
            self._flow_box.remove(child)
            child = next_child

        if not os.path.isdir(self._current_dir):
            self._show_folder_error(
                f"The folder {self._current_dir} does not exist", at_startup
            )
            return

        files = []
        try:
            for entry in sorted(os.listdir(self._current_dir)):
                path = os.path.join(self._current_dir, entry)
                if not os.path.isfile(path):
                    continue
                ext = Path(entry).suffix.lower()
                if ext in SCAN_EXTENSIONS:
                    files.append(path)
        except OSError as e:
            self._show_folder_error(
                f"The folder {self._current_dir} cannot be read: {e.strerror or e}",
                at_startup,
            )
            return

        if not files:
            self._count_label.set_text(f"No scan files found in {self._current_dir}")
            self._stack.set_visible_child_name("empty")
            return

        self._count_label.set_text(f"{len(files)} file(s) in {self._current_dir}")
        self._visible_files = files
        self._stack.set_visible_child_name("grid")

        for path in files:
            child = self._create_file_item(path)
            self._flow_box.append(child)

    def _show_folder_error(self, problem, at_startup):
        """The folder cannot be listed: a banner, and no files (#255)."""
        self._stack.set_visible_child_name("empty")
        self._count_label.set_text(problem if at_startup else "")
        if not at_startup:
            self._banner.show(problem, FOLDER_FAILED_NEXT_STEP)

    def _create_file_item(self, path: str) -> Gtk.FlowBoxChild:
        """Create a FlowBoxChild with a thumbnail and filename for a scan file."""
        child = Gtk.FlowBoxChild()

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        box.set_margin_top(8)
        box.set_margin_bottom(8)
        box.set_margin_start(8)
        box.set_margin_end(8)
        box.add_css_class("card")

        # Thumbnail (loaded asynchronously)
        thumb = Gtk.Image()
        thumb.set_size_request(THUMB_WIDTH, THUMB_HEIGHT)
        # GTK 4 name; GTK 3's set_icon_name does not exist (issue #191).
        thumb.set_from_icon_name("image-missing-symbolic")
        box.append(thumb)

        # Filename label
        name_label = Gtk.Label(label=Path(path).name)
        name_label.set_ellipsize(3)  # Pango.EllipsizeMode.END
        name_label.set_max_width_chars(25)
        box.append(name_label)

        # File size label
        try:
            size = os.path.getsize(path)
            if size > 1024 * 1024:
                size_label = Gtk.Label(label=f"{size // (1024 * 1024)} MiB")
            else:
                size_label = Gtk.Label(label=f"{size // 1024} KiB")
        except OSError:
            size_label = Gtk.Label(label="?")
        size_label.add_css_class("dim-label")
        size_label.add_css_class("caption")
        box.append(size_label)

        child.set_child(box)

        # Load thumbnail in background
        def load_thumb():
            pixbuf = self._generate_thumbnail(path)
            if pixbuf:
                GLib.idle_add(lambda: thumb.set_from_pixbuf(pixbuf))
            else:
                GLib.idle_add(
                    lambda: thumb.set_from_icon_name("image-x-generic-symbolic")
                )

        thread = threading.Thread(target=load_thumb, daemon=True)
        thread.start()

        return child

    def _generate_thumbnail(self, path: str):
        """Generate a thumbnail GdkPixbuf for a scan file."""
        # Each thumbnail gets its own temporary file (issue #220): a name
        # built from the file's stem made scans from one session, which
        # share their first characters, overwrite each other's picture.
        temp_path = None
        try:
            from PIL import Image

            fd, temp_path = tempfile.mkstemp(prefix="densilume-thumb-", suffix=".png")
            os.close(fd)
            with Image.open(path) as im:
                im.thumbnail((THUMB_WIDTH, THUMB_HEIGHT))
                im.save(temp_path, "PNG")
            return GdkPixbuf.Pixbuf.new_from_file_at_size(
                temp_path, THUMB_WIDTH, THUMB_HEIGHT
            )
        except Exception:
            return None
        finally:
            if temp_path is not None:
                try:
                    os.unlink(temp_path)
                except OSError:
                    pass

    def _on_selection_changed(self, flow_box):
        """"Open in Edit" is sensitive only while a file is selected."""
        self._open_edit_button.set_sensitive(bool(flow_box.get_selected_children()))

    def _selected_file_path(self):
        """The selected file's path, or None."""
        selected = self._flow_box.get_selected_children()
        if not selected:
            return None
        index = selected[0].get_index()
        files = getattr(self, "_visible_files", [])
        if 0 <= index < len(files):
            return files[index]
        return None

    def _on_open_in_edit(self, _button):
        """Send the selected file to the Edit pane (issue #75)."""
        path = self._selected_file_path()
        if not path:
            return
        root = self.get_ancestor(Gtk.Window)
        if root and hasattr(root, "open_in_edit"):
            root.open_in_edit([path])

    def _on_file_activated(self, flow_box, child):
        """Handle double-click on a file — send it to Convert."""
        # Find the path from the child's stored data
        index = child.get_index()
        files = getattr(self, "_visible_files", [])
        if 0 <= index < len(files):
            path = files[index]
            loaded = recipe.load_sidecar(path)
            if loaded["status"] == "loaded":
                saved = f"saved settings: {recipe.describe(loaded['recipe'])}"
            elif loaded["status"] == "newer":
                saved = "saved settings are from a newer version — defaults"
            elif loaded["status"] == "corrupt":
                saved = "saved settings unreadable — defaults"
            else:
                saved = "no saved settings"
            self._status_label.set_text(f"Selected: {path} — {saved}")

            # Notify the window
            root = self.get_ancestor(Gtk.Window)
            if root and hasattr(root, "on_scan_complete"):
                root.on_scan_complete(path)
