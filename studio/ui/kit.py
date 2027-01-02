"""The UI kit: shared controls for feedback and plain text (issue #255).

Every pane shows progress, errors, confirmations and names the same way,
because every pane uses these controls instead of its own copy:

- **Plain text** — :func:`plain_row` (issue #219): an ``Adw.ActionRow``
  whose title and subtitle are never read as Pango markup, so a name
  such as "Rolls & Scans" or "Roll <3>.tif" shows exactly as written.
- **Toasts** — :func:`show_toast`: a short note when something
  finishes. It goes to the nearest *toast host* (see below), which is
  the main window in the app.
- **Error banners** — :class:`ErrorBanner`: an error, always with a
  next step, at the top of a pane under its header. It stays until it
  is closed or the action that failed is started again (River,
  2026-12-25).
- **Confirmations** — :func:`confirm`: an ``Adw.AlertDialog`` that asks
  before a destructive action. Cancel is the default; only the
  destructive answer runs the action.
- **Progress wording** — :class:`ProgressWording`: one sentence, "N of M
  ‹things› ‹verb›", while running, when done and when stopped, e.g.
  ``3 of 8 files converted…``, ``Done — 7 of 8 files converted, 1
  failed`` and ``Stopped — 3 of 8 files converted. The file already
  running finished first.`` (River, 2026-12-25).
- **Status line** — :func:`status_line`: a pane's one-line status,
  plain text that wraps.
- **Status light** — :class:`StatusLightRow` and :class:`StatusLight`
  (issue #257, the status bar): a coloured light that is never shown
  without its words; the words are also part of the light's accessible
  name, so the state never depends on colour alone.
- **Numeric readout** — :class:`NumericReadout`: a number with tabular
  figures and an accessible name that includes the value.
- **File dialogs** — :func:`choose_files`: ``Gtk.FileDialog`` (GTK
  4.10+) with one place for its asynchronous answer, a cancel that does
  nothing, and filters and a starting folder.
- **Scaffolding** — :class:`ScrollingSection` and :class:`ActionBar`:
  a scrolling pane body and a row of primary actions. The panes that are
  one long column scroll through :func:`create_pane_body`, under the
  heading :func:`add_pane_heading` keeps in place (#407). The rest is
  adopted in the later layout work (#251). :func:`pane_scroller` is the
  two-way scroller every pane sits in inside the main window (#257).
- **Places** — :func:`place_name`: the name of the workspace or drawer a
  widget is in ("Capture", "Jobs"), for "see …" texts (#257).
- **Status reports** — :func:`report_scanner` and
  :func:`report_activity`: what the main window's status bar shows, the
  scanner's light and the runs going on now (#257). They find their
  host the way toasts do (below): the main window, which writes the
  session.

**Toast hosts.** :func:`show_toast` gives the toast to the nearest
widget, from the caller's widget up through its parents and then its
window's transient parents, that has a callable public ``show_toast``
attribute. ``StudioWindow.show_toast`` puts it on the main window's
toast overlay; the Preview window has none of its own, so its toasts
reach the main window through its transient parent. A pane built on its
own (as tests do) has no host and its toasts are dropped;
``tests/gui_harness.collect_toasts`` gives such a pane a host that
records them.

**Out of view.** :func:`is_out_of_view` tells whether a widget is on a
page nobody can see now: a page its ``Gtk.Stack`` does not show, or a
widget an ancestor with a callable public ``is_child_shown(widget)``
says it hides (the closed Jobs drawer, #257).

**Threads.** Every function here touches widgets and must run on the
GTK main thread. Work on a worker thread reports back through
``GLib.idle_add`` first.

**Markup.** Text from a file name, a path or an error is never parsed
as markup anywhere here: each control switches markup off explicitly
instead of trusting a libadwaita default that has changed between
versions.

The minimum platform is GTK 4.22 and libadwaita 1.9 (ADR-0012, Platform
and drawing; Luz, 2027-01-01).

Issue: https://github.com/NRC2021/densilume/issues/255
Issue: https://github.com/NRC2021/densilume/issues/257

Run the tests from the repo root:

    GTK_A11Y=none python3 -m unittest tests.test_kit tests.test_feedback tests.test_shell_widgets -v
"""

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, Gio, GLib, Gtk, Pango  # noqa: E402

from .a11y import set_accessible_label  # noqa: E402

# --- plain text (issue #219) ---------------------------------------------


def plain_row(title="", subtitle=None, **props):
    """A new ``Adw.ActionRow`` whose title and subtitle are plain text,
    never markup.

    ``props`` are any other construct properties of the row. Markup is
    switched off before the title and subtitle are set, so later
    ``set_title``/``set_subtitle`` calls are plain text too. Use it for
    every row whose title or subtitle can hold a file or folder name, a
    path, a user-chosen name or an error message (issue #219).
    """
    row = Adw.ActionRow(**props)
    row.set_use_markup(False)
    row.set_title("" if title is None else str(title))
    if subtitle is not None:
        row.set_subtitle(str(subtitle))
    return row


def status_line(text=""):
    """A pane's status line: plain text, left-aligned, wrapping.

    Long paths and error text wrap instead of widening the window.
    """
    label = Gtk.Label()
    label.set_use_markup(False)
    label.set_text(str(text))
    label.set_halign(Gtk.Align.START)
    label.set_xalign(0.0)
    label.set_wrap(True)
    return label


# --- toasts -------------------------------------------------------------

#: How long a toast stays, in seconds.
TOAST_TIMEOUT_SECONDS = 5


def make_toast(message):
    """A plain-text ``Adw.Toast`` for ``message`` (markup switched off)."""
    toast = Adw.Toast(title=str(message))
    toast.set_use_markup(False)
    toast.set_timeout(TOAST_TIMEOUT_SECONDS)
    return toast


def _host(widget, attribute):
    """The nearest object with a callable public ``attribute``, or None.

    Looks at ``widget``, then each parent up to its window, then the
    window's transient parents (the Preview window reaches the main
    window this way). :func:`toast_host` and the status reports
    (:func:`report_scanner`, :func:`report_activity`) all walk the same
    way.
    """
    # Each visited object is kept alive in ``seen``: PyGObject hands out
    # short-lived wrappers, and a freed wrapper's id() can be reused by
    # the next one, which would end the walk early.
    seen = {}
    current = widget
    while current is not None and id(current) not in seen:
        seen[id(current)] = current
        if callable(getattr(current, attribute, None)):
            return current
        parent = current.get_parent() if isinstance(current, Gtk.Widget) else None
        if parent is None and isinstance(current, Gtk.Window):
            parent = current.get_transient_for()
        current = parent
    return None


def toast_host(widget):
    """The nearest toast host for ``widget``, or None.

    Looks at ``widget``, then each parent up to its window, then the
    window's transient parents. A host is anything with a callable
    public ``show_toast`` attribute.
    """
    return _host(widget, "show_toast")


def show_toast(widget, message):
    """Raise a toast for ``widget`` on its toast host (see the module doc).

    A widget without a host (a pane built on its own) drops the toast.
    Main thread only.
    """
    host = toast_host(widget)
    if host is not None:
        host.show_toast(str(message))


# --- status reports (issue #257) -----------------------------------------

#: A run that holds the scanner (a scan, a preview, scan jobs); the same
#: word as ``studio.session.KIND_SCANNER``.
ACTIVITY_SCANNER = "scanner"
#: Any other long run (converting, applying a preset, exporting); the
#: same word as ``studio.session.KIND_WORK``.
ACTIVITY_WORK = "work"


def report_scanner(widget, state, words, detail=""):
    """Tell the status bar what the scanner's light shows.

    ``state`` is one of the ``LIGHT_*`` states, ``words`` the words
    beside the light and ``detail`` the longer line for its tooltip.
    It goes to the nearest host with a callable public
    ``report_scanner`` (the main window, which writes the session); a
    pane built on its own has none, and the report is dropped. Main
    thread only.
    """
    host = _host(widget, "report_scanner")
    if host is not None:
        host.report_scanner(state, words, detail)


def report_activity(widget, key, kind, text, running):
    """Tell the status bar about a long run: started, progressed or ended.

    ``key`` names the run (one per pane run, e.g. ``"convert"``),
    ``kind`` is :data:`ACTIVITY_SCANNER` or :data:`ACTIVITY_WORK`,
    ``text`` the sentence the run already shows and ``running`` False
    once it has ended. Same host walk as :func:`report_scanner` (the
    host's public ``report_activity``). Main thread only.
    """
    host = _host(widget, "report_activity")
    if host is not None:
        host.report_activity(key, kind, text, running)


# --- error banners -----------------------------------------------------

#: The banner's one button: it closes the banner.
BANNER_CLOSE_LABEL = "Close"


def banner_text(problem, next_step):
    """``problem`` and ``next_step`` as one banner sentence pair.

    Both are required: an error banner always says what to do next.
    """
    problem = str(problem or "").strip()
    next_step = str(next_step or "").strip()
    if not problem or not next_step:
        raise ValueError("an error banner needs a problem and a next step")
    if problem[-1] not in ".!?…":
        problem += "."
    return f"{problem} {next_step}"


#: The longest problem a banner spells out; the rest is in its tooltip,
#: so the next step after it is never pushed out of the banner.
PROBLEM_LIMIT = 300
#: The longest problem a toast repeats for a pane that is not in view.
TOAST_PROBLEM_LIMIT = 120
#: The most names a problem lists before "and N more".
NAMES_LIMIT = 6
#: The toast for an error in a pane that is not in view.
ERROR_ELSEWHERE_TOAST = "{problem} — see {place}"


def shorten(text, limit):
    """``text`` on one line, cut at a word to at most ``limit`` characters.

    A cut text ends in "…"; a text that fits is returned as it is.
    """
    text = " ".join(str(text).splitlines()).strip()
    if len(text) <= limit:
        return text
    cut = text[: limit - 1]
    head, space, _rest = cut.rpartition(" ")
    # One very long word (a path) is cut where the limit falls.
    if space and len(head) > limit // 2:
        cut = head
    return cut.rstrip(" ,;:.") + "…"


def list_names(names):
    """``a, b, c``, or the first six names and ``and N more``."""
    names = [str(name) for name in names]
    if len(names) <= NAMES_LIMIT:
        return ", ".join(names)
    return f"{', '.join(names[:NAMES_LIMIT])} and {len(names) - NAMES_LIMIT} more"


def is_out_of_view(widget):
    """True when ``widget`` is on a page or in a part nobody can see now.

    That is a page its ``Gtk.Stack`` does not show, or a widget an
    ancestor with a callable public ``is_child_shown(widget)`` says it
    hides (the closed Jobs drawer, issue #257; it is asked about
    ``widget`` itself). The stack is asked for
    its page, not GTK for what is drawn: while one page slides out and
    another in, GTK counts both as visible.
    """
    original = widget
    parent = widget.get_parent()
    while parent is not None:
        if isinstance(parent, Gtk.Stack) and parent.get_visible_child() is not widget:
            return True
        is_child_shown = getattr(parent, "is_child_shown", None)
        if callable(is_child_shown) and not is_child_shown(original):
            return True
        widget, parent = parent, parent.get_parent()
    return False


#: The button that opens a file in Develop's Edit view, the same words in
#: Library, Compare and Convert (#257, River R1).
OPEN_IN_DEVELOP_LABEL = "Open in Develop"


def place_name(widget):
    """The name of the workspace or drawer ``widget`` is in, or None.

    Found like :func:`toast_host`: the nearest of ``widget``, its parents
    and then its window's transient parents with a public string
    ``place_name`` attribute (issue #257: "Capture", "Develop", "Jobs").
    """
    seen = {}
    current = widget
    while current is not None and id(current) not in seen:
        seen[id(current)] = current
        name = getattr(current, "place_name", None)
        if isinstance(name, str) and name:
            return name
        parent = current.get_parent() if isinstance(current, Gtk.Widget) else None
        if parent is None and isinstance(current, Gtk.Window):
            parent = current.get_transient_for()
        current = parent
    return None


class ErrorBanner(Adw.Bin):
    """The errors of a pane, each with its next step, at the top of it.

    Hidden until :meth:`show`. Each error belongs to one ``action`` (a
    name the pane chooses; a pane with one action needs none). It stays
    until the person clicks ``Close`` or the pane calls :meth:`clear`
    for that same action, when it starts again or succeeds, so starting
    one action never removes the error of another. The newest error is
    shown; closing or clearing it brings back the one before.

    ``pane`` is the pane's name. When it is set, an error that arrives
    while the pane is out of view also raises a toast that says where to
    look: the workspace or drawer the pane is in (:func:`place_name`,
    e.g. "see Develop", "see Jobs"; #257), or ``pane`` itself for a pane
    that is in none. Plain text: a file name with ``&`` or ``<`` shows
    exactly as written.
    """

    def __init__(self, pane=None, **kwargs):
        super().__init__(**kwargs)
        self._pane = pane
        self._errors = {}  # action -> (text, tooltip), oldest first
        self._banner = Adw.Banner()
        self._banner.set_use_markup(False)
        self._banner.set_button_label(BANNER_CLOSE_LABEL)
        self._banner.set_revealed(False)
        self._banner.connect("button-clicked", lambda _banner: self.close())
        _show_every_line(self._banner)
        self.set_child(self._banner)
        # Hidden, it takes no room at all: a pane's box spacing would
        # otherwise leave a gap under the header for an empty banner.
        self.set_visible(False)

    def show(self, problem, next_step, action="", details=None, announce=True):
        """Show ``problem`` and ``next_step`` (both required) for ``action``.

        A problem over ``PROBLEM_LIMIT`` characters is shortened and the
        tooltip has all of it; ``details`` is a fuller text for the
        tooltip. ``announce=False`` is for a caller that raises its own
        toast about the same failure.
        """
        short = shorten(problem or "", PROBLEM_LIMIT)
        text = banner_text(short, next_step)
        full = str(details or problem).strip()
        self._errors.pop(action, None)  # the newest error goes last
        self._errors[action] = (text, full if full != short else None)
        self._show_newest()
        if announce and self._pane and is_out_of_view(self):
            problem = shorten(problem, TOAST_PROBLEM_LIMIT).rstrip(".")
            place = place_name(self) or self._pane
            show_toast(self, ERROR_ELSEWHERE_TOAST.format(problem=problem, place=place))

    def clear(self, action=""):
        """Drop the error of ``action`` (it is being tried again, or fixed)."""
        if self._errors.pop(action, None) is not None:
            self._show_newest()

    def close(self):
        """``Close``: drop the error shown; an earlier one shows again."""
        if self._errors:
            self._errors.popitem()
        self._show_newest()

    def _show_newest(self):
        shown = bool(self._errors)
        if shown:
            text, tooltip = list(self._errors.values())[-1]
            self._banner.set_title(text)
            self.set_tooltip_text(tooltip)
        self._banner.set_revealed(shown)
        self.set_visible(shown)

    def is_shown(self):
        """True while the banner shows an error."""
        return self.get_visible() and self._banner.get_revealed()

    def get_text(self):
        """The banner's text (problem and next step), shown or not."""
        return self._banner.get_title()


def _show_every_line(banner):
    """Let ``banner``'s text wrap to as many lines as it needs.

    ``Adw.Banner`` cuts its title after three lines, and the next step
    comes last. It has no property for this, so its label is looked up;
    if a later libadwaita builds it differently, nothing changes.
    """
    waiting = [banner]
    while waiting:
        widget = waiting.pop()
        if isinstance(widget, Gtk.Label) and widget.get_lines() > 1:
            widget.set_ellipsize(Pango.EllipsizeMode.NONE)
            widget.set_lines(-1)
            return
        child = widget.get_first_child()
        while child is not None:
            # The Close button has a label of its own.
            if not isinstance(child, Gtk.Button):
                waiting.append(child)
            child = child.get_next_sibling()


# --- confirmations -----------------------------------------------------

#: The safe answer of every confirmation; it is also the default.
CANCEL_LABEL = "Cancel"
#: Response ids of a confirmation.
RESPONSE_CANCEL = "cancel"
RESPONSE_CONFIRM = "confirm"


def confirm(widget, heading, body, confirm_label, on_confirm):
    """Ask before a destructive action; run ``on_confirm()`` only on yes.

    Shows an ``Adw.AlertDialog`` over ``widget``'s window with
    ``Cancel`` (the default, also what Escape answers) and
    ``confirm_label`` styled as destructive. Heading and body are plain
    text. The dialog is shown only over a libadwaita window, as every
    window of the app is; a widget outside one gets no dialog and the
    action never runs. Returns the dialog.
    """
    dialog = Adw.AlertDialog()
    dialog.set_heading_use_markup(False)
    dialog.set_body_use_markup(False)
    dialog.set_heading(str(heading))
    dialog.set_body(str(body))
    dialog.add_response(RESPONSE_CANCEL, CANCEL_LABEL)
    dialog.add_response(RESPONSE_CONFIRM, str(confirm_label))
    dialog.set_response_appearance(
        RESPONSE_CONFIRM, Adw.ResponseAppearance.DESTRUCTIVE
    )
    dialog.set_default_response(RESPONSE_CANCEL)
    dialog.set_close_response(RESPONSE_CANCEL)

    def on_response(_dialog, response):
        if response == RESPONSE_CONFIRM:
            on_confirm()

    dialog.connect("response", on_response)
    root = widget.get_root()
    if isinstance(root, (Adw.ApplicationWindow, Adw.Window)):
        dialog.present(root)
    return dialog


def show_message(widget, heading, body, close_label="Close"):
    """Show a plain-text ``Adw.AlertDialog`` with one Close answer.

    For information only (the keyboard shortcut list). Shown over a
    libadwaita window, like :func:`confirm`. Returns the dialog.
    """
    dialog = Adw.AlertDialog()
    dialog.set_heading_use_markup(False)
    dialog.set_body_use_markup(False)
    dialog.set_heading(str(heading))
    dialog.set_body(str(body))
    dialog.add_response("close", str(close_label))
    dialog.set_default_response("close")
    dialog.set_close_response("close")
    root = widget.get_root()
    if isinstance(root, (Adw.ApplicationWindow, Adw.Window)):
        dialog.present(root)
    return dialog


# --- progress wording ------------------------------------------------------


class ProgressWording:
    """One sentence for a batch: "N of M ‹things› ‹verb›" (issue #255).

    The count is what finished successfully; failures are added as
    ", N failed". The same sentence is used while running, when done
    and when stopped (River, 2026-12-25). ``count_text`` and
    ``one_text`` are the count's templates for several things and for
    one (``"{done} of {total} files converted"``); ``running_item``
    names what the honest stop waits for, which is not always one of
    the things counted (the Queue counts files but stops between
    conversions). Every sentence is a template here, so the manual can
    quote it word for word.
    """

    #: While the batch runs.
    RUNNING_TEXT = "{count}…"
    #: When every item ran.
    FINISHED_TEXT = "Done — {count}"
    #: After an honest stop: the item already running finished first.
    STOPPED_TEXT = "Stopped — {count}. The {item} already running finished first."
    #: Added to the count, after a comma, when anything failed.
    FAILED_TEXT = "{failed} failed"

    def __init__(self, count_text, one_text, running_item):
        self.count_text = count_text
        self.one_text = one_text
        self.running_item = running_item

    def count(self, done, total, failed=0):
        """``3 of 8 files converted`` (``, 1 failed`` when any failed)."""
        template = self.one_text if total == 1 else self.count_text
        text = template.format(done=done, total=total)
        if failed:
            text += ", " + self.FAILED_TEXT.format(failed=failed)
        return text

    def running(self, done, total, failed=0):
        """While the batch runs: ``3 of 8 files converted…``."""
        return self.RUNNING_TEXT.format(count=self.count(done, total, failed))

    def finished(self, done, total, failed=0):
        """When every item ran: ``Done — 8 of 8 files converted``."""
        return self.FINISHED_TEXT.format(count=self.count(done, total, failed))

    def stopped(self, done, total, failed=0):
        """After an honest stop: ``Stopped — 3 of 8 files converted. The
        file already running finished first.``"""
        return self.STOPPED_TEXT.format(
            count=self.count(done, total, failed), item=self.running_item
        )

    @staticmethod
    def add_notes(sentence, notes):
        """``sentence`` followed by ``notes`` (``; 1 archive(s) skipped``).

        The stopped sentence already ends with a full stop, so there the
        notes follow as a sentence of their own.
        """
        if notes and sentence.endswith("."):
            return f"{sentence} {notes.removeprefix('; ')}."
        return sentence + notes


#: Convert pane: each selected converter on the scan.
CONVERTERS_FINISHED = ProgressWording(
    "{done} of {total} converters finished",
    "{done} of {total} converter finished",
    running_item="converter",
)
#: Convert pane, Convert Selected Frames: every frame × converter.
CONVERSIONS_FINISHED = ProgressWording(
    "{done} of {total} conversions finished",
    "{done} of {total} conversion finished",
    running_item="conversion",
)
#: Queue pane, Convert mode: a file counts once all its converters ran
#: and one passed; the stop lands between conversions.
FILES_CONVERTED = ProgressWording(
    "{done} of {total} files converted",
    "{done} of {total} file converted",
    running_item="conversion",
)
#: Queue pane, Apply Preset mode, and the Edit pane's Apply Preset to All
#: Files (issue #401): the stop lands between files.
FILES_SAVED = ProgressWording(
    "{done} of {total} files saved",
    "{done} of {total} file saved",
    running_item="file",
)
#: Queue pane, Scan Jobs mode: the stop lands between exposures.
EXPOSURES_SCANNED = ProgressWording(
    "{done} of {total} exposures scanned",
    "{done} of {total} exposure scanned",
    running_item="exposure",
)


# --- status light -----------------------------------------------------------

#: Status light states and the style class each one colours the light with.
LIGHT_OK = "ok"
LIGHT_WARNING = "warning"
LIGHT_ERROR = "error"
LIGHT_IDLE = "idle"
_LIGHT_CLASSES = {
    LIGHT_OK: "success",
    LIGHT_WARNING: "warning",
    LIGHT_ERROR: "error",
    LIGHT_IDLE: "dim-label",
}
#: The light itself: a filled circle from the icon theme.
LIGHT_ICON = "media-record-symbolic"


def _paint_light(light, state):
    """Colour ``light`` for ``state`` (one of the ``LIGHT_*`` constants)."""
    if state not in _LIGHT_CLASSES:
        raise ValueError(f"unknown status light state: {state!r}")
    for css_class in _LIGHT_CLASSES.values():
        light.remove_css_class(css_class)
    light.add_css_class(_LIGHT_CLASSES[state])


def _light_words(title):
    title = str(title or "").strip()
    if not title:
        raise ValueError("a status light always has words beside it")
    return title


class StatusLightRow(Adw.ActionRow):
    """A row with a coloured status light and its words (issue #255).

    The light is the row's prefix and its words are the row's title:
    :meth:`set_status` sets both at once, so the light is never shown
    without words. The light's accessible name is ``"<subject>:
    <words>"``, so its state is in its name and never only in its
    colour. Title and subtitle are plain text.
    """

    def __init__(self, subject, state=LIGHT_IDLE, title="", subtitle=""):
        super().__init__()
        self.set_use_markup(False)
        self._subject = str(subject)
        self._state = None
        self._light = Gtk.Image.new_from_icon_name(LIGHT_ICON)
        self._light.set_valign(Gtk.Align.CENTER)
        self.add_prefix(self._light)
        self.set_status(state, title or "…", subtitle)

    def set_status(self, state, title, subtitle=""):
        """Show ``state`` with ``title`` as its words (both required)."""
        title = _light_words(title)
        _paint_light(self._light, state)
        self._state = state
        self.set_title(title)
        self.set_subtitle(str(subtitle or ""))
        set_accessible_label(self._light, f"{self._subject}: {title}")

    def get_state(self):
        """The light's state: one of the ``LIGHT_*`` constants."""
        return self._state


class StatusLight(Gtk.Box):
    """A coloured status light and its words, in a plain box (issue #257).

    The status bar's scanner light: :class:`StatusLightRow` without the
    row. :meth:`set_status` sets the light and its words at once, so the
    light is never shown without words; ``detail`` (a longer line) is
    the tooltip. The light's accessible name is ``"<subject>: <words>"``
    (River's #255 answer 4), so its state is in its name and never only
    in its colour. The words are plain text and never widen the window:
    they are cut with "…" when there is no room, and the tooltip has
    them whole.
    """

    def __init__(self, subject, state=LIGHT_IDLE, words="…", detail=""):
        super().__init__(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self._subject = str(subject)
        self._state = None
        self._light = Gtk.Image.new_from_icon_name(LIGHT_ICON)
        self._light.set_valign(Gtk.Align.CENTER)
        self.append(self._light)
        self._label = Gtk.Label()
        self._label.set_use_markup(False)
        self._label.set_xalign(0.0)
        self._label.set_ellipsize(Pango.EllipsizeMode.END)
        self.append(self._label)
        self.set_status(state, words, detail)

    def set_status(self, state, words, detail=""):
        """Show ``state`` with ``words`` beside it; ``detail`` is the tooltip."""
        words = _light_words(words)
        _paint_light(self._light, state)
        self._state = state
        self._label.set_text(words)
        detail = str(detail or "").strip()
        self.set_tooltip_text(f"{words}\n{detail}" if detail else words)
        set_accessible_label(self._light, f"{self._subject}: {words}")

    def get_state(self):
        """The light's state: one of the ``LIGHT_*`` constants."""
        return self._state

    def get_words(self):
        """The words beside the light."""
        return self._label.get_text()

    def get_light(self):
        """The light itself (named ``"<subject>: <words>"``)."""
        return self._light


# --- numeric readout --------------------------------------------------------


class NumericReadout(Gtk.Box):
    """A number with tabular figures, named with its value (issue #255).

    ``set_value(12.5, "mm", digits=1)`` shows ``12.5 mm``; the accessible
    name is ``"<name>: 12.5 mm"``, so a screen reader hears the value.
    """

    def __init__(self, name, value=None, unit="", digits=0):
        super().__init__()
        self._name = str(name)
        self._label = Gtk.Label()
        self._label.set_use_markup(False)
        self._label.add_css_class("numeric")
        self.append(self._label)
        self.set_value(value, unit, digits)

    def set_value(self, value, unit="", digits=0):
        """Show ``value`` (None shows a dash) with ``digits`` decimals."""
        if value is None:
            text = "—"
        else:
            text = f"{float(value):.{int(digits)}f}"
            if unit:
                text += f" {unit}"
        self._label.set_text(text)
        set_accessible_label(self, f"{self._name}: {text}")

    def get_text(self):
        """The readout as shown."""
        return self._label.get_text()


# --- scaffolding (adopted pane by pane in the layout work, #251) ------------


class ScrollingSection(Gtk.ScrolledWindow):
    """A pane body that scrolls vertically, with the panes' margins.

    ``append`` adds a child to the inner vertical box.
    """

    def __init__(self, spacing=16, margin=24):
        super().__init__()
        self.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.set_vexpand(True)
        self._box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=spacing)
        for side in ("top", "bottom", "start", "end"):
            getattr(self._box, f"set_margin_{side}")(margin)
        self.set_child(self._box)

    def append(self, widget):
        """Add ``widget`` at the end of the section."""
        self._box.append(widget)

    def get_body(self):
        """The inner vertical box."""
        return self._box


#: Room between a pane's edge and what it shows.
PANE_MARGIN = 24


def add_pane_heading(pane, header, banner):
    """Put the heading and the error banner at the top of ``pane``.

    They stay there while the body under them scrolls, so an error is
    seen however far down the pane is scrolled.
    """
    header.set_margin_top(PANE_MARGIN)
    for widget in (header, banner):
        widget.set_margin_start(PANE_MARGIN)
        widget.set_margin_end(PANE_MARGIN)
        pane.append(widget)


def create_pane_body():
    """The scrolling part of a pane, under its heading."""
    body = ScrollingSection(spacing=16, margin=PANE_MARGIN)
    # The pane's own spacing already separates the body from the heading.
    body.get_body().set_margin_top(0)
    return body


def pane_scroller(pane):
    """``pane`` in a scroller that scrolls both ways (issue #257).

    Every pane sits in one inside the main window. Once the window has
    breakpoints (the narrow layout), GTK no longer takes the window's
    smallest size from what is inside it, and whatever does not fit
    would be cut off. In this scroller the pane is laid out whole, at
    least at its own smallest size, and scrolls when the window is
    smaller than that (Luz, 2027-01-01). A pane with a scrolling body of
    its own (#407) still scrolls that body whenever the window is big
    enough for its heading. A control that gets the keyboard focus is
    scrolled into view.
    """
    scroller = Gtk.ScrolledWindow()
    scroller.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
    scroller.set_hexpand(True)
    scroller.set_vexpand(True)
    scroller.set_child(pane)
    return scroller


def leave_wheel_to_pane(number_field):
    """Let the mouse wheel over ``number_field`` scroll the pane.

    A ``Gtk.SpinButton`` takes the wheel even without the keyboard focus,
    so scrolling past one would change its number unnoticed. Typing, the
    arrow keys and the - and + buttons work as before. Returns the field.
    """
    controllers = number_field.observe_controllers()
    for index in range(controllers.get_n_items()):
        controller = controllers.get_item(index)
        if isinstance(controller, Gtk.EventControllerScroll):
            controller.set_propagation_phase(Gtk.PropagationPhase.NONE)
    return number_field


class ActionBar(Gtk.Box):
    """A centred row of actions; the primary one is a large pill button."""

    def __init__(self, spacing=12):
        super().__init__(orientation=Gtk.Orientation.HORIZONTAL, spacing=spacing)
        self.set_halign(Gtk.Align.CENTER)
        self.set_margin_top(8)

    def add_primary(self, button):
        """Add ``button`` styled as the pane's main action."""
        button.add_css_class("suggested-action")
        button.add_css_class("pill")
        button.set_size_request(200, 48)
        self.append(button)
        return button

    def add(self, button):
        """Add a secondary action."""
        self.append(button)
        return button


# --- file dialogs -----------------------------------------------------------

#: What a file dialog picks.
OPEN = "open"
OPEN_MULTIPLE = "open_multiple"
SAVE = "save"
SELECT_FOLDER = "select_folder"
_DIALOG_CALLS = {
    OPEN: ("open", "open_finish"),
    OPEN_MULTIPLE: ("open_multiple", "open_multiple_finish"),
    SAVE: ("save", "save_finish"),
    SELECT_FOLDER: ("select_folder", "select_folder_finish"),
}
#: Toast when the file dialog itself could not open (rare: the desktop's
#: file chooser failed). Cancelling a dialog is not a failure.
CHOOSER_FAILED_TEXT = "The file chooser could not open: {message}"


def file_filter(name, *patterns):
    """A ``Gtk.FileFilter`` called ``name`` matching ``patterns``."""
    entry = Gtk.FileFilter()
    entry.set_name(name)
    for pattern in patterns:
        entry.add_pattern(pattern)
    return entry


def _was_dismissed(error):
    """True for the errors a closed or cancelled dialog finishes with."""
    return any(
        error.matches(Gtk.DialogError.quark(), int(code))
        for code in (Gtk.DialogError.DISMISSED, Gtk.DialogError.CANCELLED)
    )


def _chosen_files(answer):
    """The ``Gio.File`` objects a finished dialog returned."""
    if answer is None:
        return []
    if isinstance(answer, Gio.File):
        return [answer]
    files = []
    for index in range(answer.get_n_items()):
        item = answer.get_item(index)
        if item is not None:
            files.append(item)
    return files


def choose_files(
    widget, mode, title, on_chosen, filters=(), folder=None, name=None
):
    """Ask for files with ``Gtk.FileDialog``; call ``on_chosen(files)``.

    ``mode`` is :data:`OPEN`, :data:`OPEN_MULTIPLE`, :data:`SAVE` or
    :data:`SELECT_FOLDER`. ``on_chosen`` gets a list of ``Gio.File``
    (one for every mode but OPEN_MULTIPLE); a file may be non-local, so
    its ``get_path()`` can be None. A cancelled dialog calls nothing. A
    dialog that could not open raises a toast. ``filters`` are
    ``Gtk.FileFilter`` objects (the first is the default); ``folder`` is
    a local folder to start in, used only when it exists; ``name`` is
    the suggested file name for SAVE. Returns the dialog.
    """
    begin, finish = _DIALOG_CALLS[mode]
    dialog = Gtk.FileDialog()
    dialog.set_title(str(title))
    dialog.set_modal(True)
    filters = list(filters)
    if filters:
        store = Gio.ListStore.new(Gtk.FileFilter)
        for entry in filters:
            store.append(entry)
        dialog.set_filters(store)
        dialog.set_default_filter(filters[0])
    if folder and GLib.file_test(str(folder), GLib.FileTest.IS_DIR):
        dialog.set_initial_folder(Gio.File.new_for_path(str(folder)))
    if name:
        dialog.set_initial_name(str(name))

    def on_finished(source, result):
        try:
            answer = getattr(source, finish)(result)
        except GLib.Error as error:
            if not _was_dismissed(error):
                show_toast(widget, CHOOSER_FAILED_TEXT.format(message=error.message))
            return
        files = _chosen_files(answer)
        if files:
            on_chosen(files)

    root = widget.get_root()
    parent = root if isinstance(root, Gtk.Window) else None
    getattr(dialog, begin)(parent, None, on_finished)
    return dialog
