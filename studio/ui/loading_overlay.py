"""The loading overlay shown while the app starts (issue #176).

A dark translucent scrim that covers the main window's panes, with a
centred card in front of it: a spinner, a heading and a running list of
status messages. The window adds it on top of its panes with
``Gtk.Overlay.add_overlay`` while the startup checks run
(``studio/startup.py``) and hides it when the last one has reported.

The scrim is a plain widget that takes every pointer event over the
panes, so nothing underneath can be clicked while it is shown. The
window also makes the panes insensitive and disables its shortcut
actions, which covers the keyboard.

The spinner is libadwaita's ``Adw.Spinner`` (libadwaita 1.6 and later).
Older libadwaita, such as CI's ubuntu-latest, has no ``Adw.Spinner``,
and there the overlay falls back to a running ``Gtk.Spinner``. No GIF
asset is used: GTK4 cannot play one by itself, and the built-in
spinner follows the theme and dark mode.
"""

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, Gtk

#: Pixel size of the spinner on the card.
SPINNER_SIZE = 48

#: Icon shown in front of each message, by message kind.
MESSAGE_ICONS = {
    "started": "content-loading-symbolic",
    "finished": "object-select-symbolic",
    "failed": "dialog-warning-symbolic",
}

#: CSS classes defined in ``studio/ui/style.css``.
SCRIM_CSS_CLASS = "loading-scrim"
CARD_CSS_CLASS = "loading-card"
MESSAGE_CSS_CLASS = "loading-message"
FAILED_MESSAGE_CSS_CLASS = "loading-message-failed"


def _set_accessible_label(widget, label):
    """Best-effort screen-reader label for a widget (issue #8)."""
    try:
        widget.update_property([Gtk.AccessibleProperty.LABEL], [label])
    except Exception:
        pass


def create_spinner() -> Gtk.Widget:
    """The spinning indicator: ``Adw.Spinner``, or ``Gtk.Spinner`` before libadwaita 1.6."""
    spinner_class = getattr(Adw, "Spinner", None)
    if spinner_class is not None:
        spinner = spinner_class()
    else:
        spinner = Gtk.Spinner()
        spinner.set_spinning(True)
    spinner.set_size_request(SPINNER_SIZE, SPINNER_SIZE)
    spinner.set_halign(Gtk.Align.CENTER)
    return spinner


class LoadingOverlay(Gtk.Box):
    """Darkened scrim with a spinner, a heading and a list of status messages."""

    def __init__(self, heading: str):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.add_css_class(SCRIM_CSS_CLASS)
        self.set_hexpand(True)
        self.set_vexpand(True)
        self.set_can_target(True)  # swallow clicks meant for the panes below
        self.set_can_focus(False)

        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16)
        card.add_css_class(CARD_CSS_CLASS)
        card.set_halign(Gtk.Align.CENTER)
        card.set_valign(Gtk.Align.CENTER)
        card.set_hexpand(True)
        card.set_vexpand(True)
        card.set_size_request(380, -1)
        self.append(card)
        self._card = card

        self._spinner = create_spinner()
        card.append(self._spinner)

        self._heading_label = Gtk.Label(label=heading)
        self._heading_label.add_css_class("title-3")
        self._heading_label.set_wrap(True)
        self._heading_label.set_justify(Gtk.Justification.CENTER)
        card.append(self._heading_label)
        _set_accessible_label(card, heading)

        self._message_list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        card.append(self._message_list)
        self._messages = []

    def get_heading(self) -> str:
        """The heading text on the card."""
        return self._heading_label.get_text()

    def get_spinner(self) -> Gtk.Widget:
        """The spinner widget (``Adw.Spinner`` or ``Gtk.Spinner``)."""
        return self._spinner

    def get_messages(self) -> list:
        """Every message shown so far, oldest first, as ``(kind, text)`` pairs."""
        return list(self._messages)

    def add_message(self, kind: str, text: str) -> None:
        """Append one status line; ``kind`` is "started", "finished" or "failed"."""
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        row.add_css_class(MESSAGE_CSS_CLASS)
        icon = Gtk.Image.new_from_icon_name(MESSAGE_ICONS.get(kind, MESSAGE_ICONS["started"]))
        row.append(icon)
        label = Gtk.Label(label=text, xalign=0.0)
        label.set_wrap(True)
        label.set_hexpand(True)
        if kind == "started":
            label.add_css_class("dim-label")
        elif kind == "failed":
            row.add_css_class(FAILED_MESSAGE_CSS_CLASS)
        row.append(label)
        self._message_list.append(row)
        self._messages.append((kind, text))
        self._announce(text)

    def _announce(self, text: str) -> None:
        """Best-effort screen-reader announcement (``Gtk.Accessible.announce``, GTK 4.14+)."""
        announce = getattr(self._card, "announce", None)
        if announce is None:
            return
        try:
            announce(text, Gtk.AccessibleAnnouncementPriority.MEDIUM)
        except Exception:
            pass
