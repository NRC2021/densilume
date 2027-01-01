"""Lumenosity — GTK4/libadwaita application entry point."""

import sys
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")

from gi.repository import Adw, Gdk, Gio, GLib, Gtk

from . import migrate_names
from .ui.window import StudioWindow
from .version import VERSION

#: The application id (GApplication, D-Bus and the Wayland app id; issue
#: #420). Its form follows Flathub's rules for an app hosted on GitHub:
#: everything before the last part lowercase (Luz, 2026-12-30; ADR-0013).
#: The menu entry ``install.sh`` writes is named after it, and its
#: ``StartupWMClass`` is this id.
APP_ID = "io.github.nrc2021.Lumenosity"

#: The shared stylesheet (issue #56 — one design language for every
#: pane: rounded cards, accent color, generous spacing, consistent
#: header typography).
STYLE_CSS = Path(__file__).resolve().parent / "ui" / "style.css"


def load_styles():
    """Load ``studio/ui/style.css`` for the default display (issue #56).

    Returns True when the provider was attached. Headless runs (no
    display) and a missing stylesheet degrade gracefully: the app
    keeps working with the stock libadwaita look.
    """
    try:
        css_bytes = STYLE_CSS.read_bytes()
    except OSError:
        return False
    provider = Gtk.CssProvider()
    try:
        # GTK >= 4.12; load_from_data (older GTK4) is deprecated here.
        provider.load_from_string(css_bytes.decode("utf-8"))
    except AttributeError:
        provider.load_from_data(css_bytes)
    except (GLib.Error, UnicodeDecodeError):
        return False
    display = Gdk.Display.get_default()
    if display is None:
        return False
    Gtk.StyleContext.add_provider_for_display(
        display,
        provider,
        Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
    )
    return True


class StudioApp(Adw.Application):
    """Main application class for Lumenosity."""

    def __init__(self, notes=()):
        super().__init__(
            application_id=APP_ID,
            flags=Gio.ApplicationFlags.HANDLES_OPEN,
        )
        self._window = None
        #: What the window says once when it opens: the notes of
        #: :func:`studio.migrate_names.carry_over` (issue #420).
        self._notes = tuple(notes)

    def _ensure_window(self):
        """Create the window on first use. Shared by activate and open."""
        if self._window is None:
            self._window = StudioWindow(application=self, notes=self._notes)
        return self._window

    def do_activate(self):
        """Called when the application is activated (no files)."""
        self._ensure_window().present()

    def do_open(self, files, n_files, hint):
        """Called when files are opened via the file manager (`%F`).

        With files present GApplication emits ``open`` instead of
        ``activate``, so this method must create and present the window.
        This PyGObject build passes the file count as a separate argument.
        """
        window = self._ensure_window()
        window.present()
        paths = [f.get_path() for f in files if f.get_path() is not None]
        window.handle_opened_files(paths)

    def do_startup(self):
        """Load styles, then set up actions and accelerators on startup."""
        Adw.Application.do_startup(self)
        load_styles()
        self._setup_actions()

    def _setup_actions(self):
        """Register application actions."""
        about_action = Gio.SimpleAction.new("about", None)
        about_action.connect("activate", self._on_about)
        self.add_action(about_action)

        quit_action = Gio.SimpleAction.new("quit", None)
        quit_action.connect("activate", self._on_quit)
        self.add_action(quit_action)
        self.set_accels_for_action("app.quit", ["<primary>q", "<primary>w"])

    def _on_about(self, action, param):
        """Show the about dialog."""
        dialog = Adw.AboutWindow(
            transient_for=self._window,
            application_name="Lumenosity",
            application_icon="camera-photo",
            version=VERSION,
            comments="Film scanning, conversion, and archival workflow.\n"
                      "Built on NegPy, darktable, Negative Vibes, minilab,\n"
                      "and FilmScanKit.",
            website="https://github.com/NRC2021/densilume",
            license_type=Gtk.License.GPL_3_0,
        )
        dialog.present()

    def _on_quit(self, action, param):
        """Quit the application."""
        self.quit()


def main():
    """Run the application.

    First, before the application object exists, copy the settings and
    the archive to the folders they have since the rename, once (issue
    #420; :mod:`studio.migrate_names`). Nothing has read a setting or
    opened the archive yet, so a part that cannot be copied can still be
    used from its old folder for this run; the window says so once.
    """
    notes = migrate_names.carry_over()
    app = StudioApp(notes=notes)
    return app.run(sys.argv)
