"""The status bar along the bottom of the main window (issue #257).

- **Start:** the scanner's light with the Scan pane's own words
  ("Epson Perfection V550 — Ready", "No scanner detected", …; River
  R8, 2026-12-30) and the detail in its tooltip (D-noscanner). While a
  run that uses the scanner goes on, the light says ``Scanning…``.
- **Middle:** the newest running job's sentence ("2 of 5 converters
  finished…"), or ``No jobs running`` (label map, New labels).

The bar only listens to the session (``studio.session``): anything that
changes the scanner or a running job writes the session, never the bar
(:meth:`StatusBar.follow`). #267 adds the Jobs badge and per-mode
progress; #412 reports the whole-roll run.

Issue: https://github.com/NRC2021/densilume/issues/257
"""

import gi

gi.require_version("Gtk", "4.0")

from gi.repository import Gtk, Pango  # noqa: E402

from .. import kit  # noqa: E402

#: The jobs line while nothing runs (label map, New labels).
NO_JOBS_TEXT = "No jobs running"
#: The light's words while a run uses the scanner.
SCANNING_TEXT = "Scanning…"
#: The light's subject: its accessible name is "Scanner: <words>".
SCANNER_SUBJECT = "Scanner"


class StatusBar(Gtk.Box):
    """The scanner light and the jobs line (see the module doc)."""

    def __init__(self):
        super().__init__(orientation=Gtk.Orientation.HORIZONTAL, spacing=18)
        self.add_css_class("main-status-bar")
        self.add_css_class("toolbar")
        self._scanner = kit.StatusLight(SCANNER_SUBJECT, kit.LIGHT_IDLE, "Checking…")
        self._scanner.set_hexpand(False)
        self.append(self._scanner)
        self._jobs = Gtk.Label()
        self._jobs.set_use_markup(False)
        self._jobs.set_xalign(0.0)
        self._jobs.set_hexpand(True)
        self._jobs.set_ellipsize(Pango.EllipsizeMode.END)
        self._jobs.add_css_class("dim-label")
        self.append(self._jobs)
        self._session = None
        self.set_jobs_text(None)

    # -- what it shows -----------------------------------------------------

    def set_scanner(self, state, words, detail=""):
        """Show the scanner's light: a ``kit.LIGHT_*`` state and its words."""
        self._scanner.set_status(state, words, detail)

    def set_jobs_text(self, text):
        """Show the running job's sentence, or ``No jobs running`` for None."""
        text = str(text or "").strip() or NO_JOBS_TEXT
        self._jobs.set_text(text)
        self._jobs.set_tooltip_text(text)

    def get_scanner_light(self):
        """The scanner light (``kit.StatusLight``)."""
        return self._scanner

    def get_jobs_text(self):
        """The jobs line as shown."""
        return self._jobs.get_text()

    # -- the session -------------------------------------------------------

    def follow(self, session):
        """Show ``session``'s scanner and running jobs, now and on each change."""
        self._session = session
        session.listen("scanner", self._on_session_changed)
        session.listen("activities", self._on_session_changed)
        self._on_session_changed(None)

    def _on_session_changed(self, _value):
        session = self._session
        scanner = session.scanner
        if session.is_scanner_busy():
            self.set_scanner(kit.LIGHT_OK, SCANNING_TEXT, scanner.words)
        else:
            self.set_scanner(scanner.state, scanner.words, scanner.detail)
        activities = session.activities
        self.set_jobs_text(activities[-1].text if activities else None)
