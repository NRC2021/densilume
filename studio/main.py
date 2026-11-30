"""Pickle Negatives Studio — GTK4/libadwaita application entry point."""

import sys
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, Gio, Gtk

from .ui.window import StudioWindow

APP_ID = "org.picklenegatives.Studio"


class StudioApp(Adw.Application):
    """Main application class for Pickle Negatives Studio."""

    def __init__(self):
        super().__init__(
            application_id=APP_ID,
            flags=Gio.ApplicationFlags.HANDLES_OPEN,
        )
        self._window = None

    def _ensure_window(self):
        """Create the window on first use. Shared by activate and open."""
        if self._window is None:
            self._window = StudioWindow(application=self)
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
        """Set up actions and accelerators on startup."""
        Adw.Application.do_startup(self)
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
            application_name="Pickle Negatives Studio",
            application_icon="camera-photo",
            version="1.0.1",
            comments="Film scanning, conversion, and archival workflow.\n"
                      "Built on NegPy, darktable, Negative Vibes, minilab,\n"
                      "and FilmScanKit.",
            website="https://github.com/pickle-negatives",
            license_type=Gtk.License.GPL_3_0,
        )
        dialog.present()

    def _on_quit(self, action, param):
        """Quit the application."""
        self.quit()


def main():
    """Run the application."""
    app = StudioApp()
    return app.run(sys.argv)
