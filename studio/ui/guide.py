"""The guided edit workflow — stepper bar for the Edit pane (issue #104, PAR-54).

An Edit pane extension (:mod:`studio.ui.edit_page`'s
``EXTENSION_MODULES`` hook): one ``Guide`` toggle button and a
stepper bar in the page's header slot that walk the user through
:data:`studio.guide_steps.STEPS` — the step's title and body,
``Back`` / ``Skip`` / ``Next``, and a ``Don't show the guide again``
check persisted in the ``guide_dismissed`` setting.

The guide moves focus and nothing else: each step calls
``EditPage.focus_tool`` for its first op that has a panel tool, and a
step without one shows ``This step's tools aren't available yet —
press Skip`` instead. It never takes or returns a recipe and never
changes one; the only setting it ever writes is ``guide_dismissed``,
and only when that check is toggled.

The widgets land in the header slot on the first file open, when the
guide also opens itself unless ``guide_dismissed`` is set. Once the
user moves past the last step the bar closes; toggling ``Guide`` on
again starts the walk over.

Issue: https://github.com/NRC2021/densilume/issues/104

Run from the repo root:

    python3 -m unittest tests.test_guide -v
"""

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk  # noqa: E402

from ..guide_steps import STEPS, GuideState  # noqa: E402
from .tools import TOOL_CLASSES  # noqa: E402

# --- fixed UI strings (copy these into the manual verbatim) -------------

GUIDE_LABEL = "Guide"
BACK_LABEL = "Back"
SKIP_LABEL = "Skip"
NEXT_LABEL = "Next"
DISMISS_LABEL = "Don't show the guide again"
NO_TOOL_TEXT = "This step's tools aren't available yet — press Skip"

#: op ids the AdjustmentPanel has a tool for (it builds one tool per
#: TOOL_CLASSES entry), so a step can name its first tool op without
#: probing the panel.
TOOL_OP_IDS = frozenset(tool_class.OP_ID for tool_class in TOOL_CLASSES)


def _set_accessible_label(widget, label):
    """Best-effort screen-reader label for a widget (issue #8)."""
    try:
        widget.update_property([Gtk.AccessibleProperty.LABEL], [label])
    except Exception:
        pass


def attach_to_edit_page(page):
    """Attach the guided workflow to ``page`` (issue #75's extension hook).

    Idempotent per page: a second call returns the guide already
    attached instead of adding another one. The return value is for
    hosts and tests that want a handle; the page itself ignores it.
    """
    existing = getattr(page, "_guide", None)
    if existing is not None:
        return existing
    guide = _Guide(page)
    page._guide = guide
    return guide


class _Guide:
    """The ``Guide`` toggle and stepper bar over one Edit page.

    Pure navigation over :class:`studio.guide_steps.GuideState`: the
    bar shows the current step and moves panel focus to its first op
    that has a tool. It never takes or returns a recipe, never calls
    ``commit_recipe``, and changes no setting while stepping — the one
    setting it writes is ``guide_dismissed``, from the dismissal check
    alone. The widgets are built on the first file open (the guide is
    about editing a file) and the bar opens itself then unless the
    guide was dismissed for good.
    """

    def __init__(self, page):
        self._page = page
        self._state = GuideState(STEPS)
        self._built = False
        self._auto_opened = False
        page.add_current_changed_callback(self._on_current_changed)

    # --- widget construction (first file open) ---------------------------

    def _ensure_widgets(self):
        """Build the toggle and the stepper bar in the page's header slot."""
        if self._built:
            return
        self._built = True

        self._toggle = Gtk.ToggleButton(label=GUIDE_LABEL)
        _set_accessible_label(self._toggle, GUIDE_LABEL)
        self._toggle.connect("toggled", self._on_toggle)
        self._page.add_header_widget(self._toggle)

        self._bar = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self._title_label = Gtk.Label()
        self._title_label.set_halign(Gtk.Align.START)
        self._title_label.set_wrap(True)
        self._body_label = Gtk.Label()
        self._body_label.set_halign(Gtk.Align.START)
        self._body_label.set_wrap(True)
        self._fallback_label = Gtk.Label(label=NO_TOOL_TEXT)
        self._fallback_label.set_halign(Gtk.Align.START)
        self._fallback_label.set_wrap(True)
        self._fallback_label.add_css_class("dim-label")

        buttons = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self._back_button = Gtk.Button(label=BACK_LABEL)
        _set_accessible_label(self._back_button, BACK_LABEL)
        self._back_button.connect("clicked", self._on_back_clicked)
        buttons.append(self._back_button)
        self._skip_button = Gtk.Button(label=SKIP_LABEL)
        _set_accessible_label(self._skip_button, SKIP_LABEL)
        self._skip_button.connect("clicked", self._on_skip_clicked)
        buttons.append(self._skip_button)
        self._next_button = Gtk.Button(label=NEXT_LABEL)
        _set_accessible_label(self._next_button, NEXT_LABEL)
        self._next_button.connect("clicked", self._on_next_clicked)
        buttons.append(self._next_button)

        # The initial state is set BEFORE the handler is connected, so
        # building the check never writes the setting.
        self._dismiss_check = Gtk.CheckButton()
        self._dismiss_check.set_label(DISMISS_LABEL)
        self._dismiss_check.set_active(self._dismissed())
        self._dismiss_check.connect("toggled", self._on_dismiss_toggled)

        self._bar.append(self._title_label)
        self._bar.append(self._body_label)
        self._bar.append(self._fallback_label)
        self._bar.append(buttons)
        self._bar.append(self._dismiss_check)
        self._bar.set_visible(False)
        self._page.add_header_widget(self._bar)

    # --- navigation ------------------------------------------------------

    def _on_toggle(self, button):
        if button.get_active():
            if self._state.done:
                self._state = GuideState(STEPS)
            self._bar.set_visible(True)
            self._show_step()
        else:
            self._bar.set_visible(False)

    def _on_back_clicked(self, _button):
        self._state.back()  # None at the first step: nothing changes
        self._show_step()

    def _on_skip_clicked(self, _button):
        if self._state.skip() is None:
            self._close()
        else:
            self._show_step()

    def _on_next_clicked(self, _button):
        if self._state.next() is None:
            self._close()
        else:
            self._show_step()

    def _close(self):
        """End the walk: hide the bar and untoggle the button."""
        self._bar.set_visible(False)
        self._toggle.set_active(False)

    def _show_step(self):
        """Show the current step and move focus to its first tool op."""
        step = self._state.current
        self._title_label.set_text(step.title)
        self._body_label.set_text(step.body)
        op_id = self._first_tool_op(step)
        if op_id is None:
            self._fallback_label.set_visible(True)
            return
        self._fallback_label.set_visible(False)
        self._page.focus_tool(op_id)

    def _first_tool_op(self, step):
        """The step's first op with a panel tool, or None when it has none."""
        for op_id in step.op_ids:
            if op_id in TOOL_OP_IDS:
                return op_id
        return None

    # --- dismissal (the only setting the guide ever writes) --------------

    def _on_dismiss_toggled(self, button):
        settings = self._page.settings
        if settings is not None:
            settings.set("guide_dismissed", bool(button.get_active()))
        if button.get_active():
            self._close()

    def _dismissed(self):
        """True when the user dismissed the guide for good."""
        settings = self._page.settings
        if settings is None:
            return False
        return bool(settings.get("guide_dismissed"))

    # --- first file open -------------------------------------------------

    def _on_current_changed(self, path):
        """Build the widgets on the first file and open unless dismissed."""
        if path is None:
            return
        self._ensure_widgets()
        if self._auto_opened:
            return
        self._auto_opened = True
        if not self._dismissed():
            self._toggle.set_active(True)
