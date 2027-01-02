"""Find and drive GTK controls by role and accessible name (issue #254).

GUI tests use this module to reach controls the way a person and a
screen reader do: by what the control is (its accessible role) and what
it is called (its accessible name), never through a page's private
attributes. Renaming a widget attribute then cannot break a test, and a
control that loses its name or becomes unreachable fails the test that
uses it.

Not a test module itself; test files import it as
``from tests import gui_harness``. GTK is imported lazily, so a test
file that imports this still loads where PyGObject is missing (the
filmscan venv); its GUI test classes skip as usual.

**Names.** :func:`accessible_name` returns the first of:

1. the name the app gave the control with
   ``studio.ui.a11y.set_accessible_label`` (GTK cannot read an
   accessible label back from Python, and CI runs with
   ``GTK_A11Y=none``, so the helper records it);
2. the control's own text: the label of a button, check box, toggle
   button, menu button or ``Gtk.Label`` (mnemonic underscores removed),
   or the title of an ``Adw`` preferences row;
3. for the built-in control inside an ``Adw.SpinRow``, ``Adw.SwitchRow``
   or ``Adw.EntryRow``, the row's title (libadwaita names it from the
   row);
4. otherwise None. A tooltip is never a name: GTK uses it as the
   description.

**Shown text.** :func:`shown_text` returns the words a control shows on
screen, so a test can check that its name begins with them (issue
#384).

**Roles.** Pass a ``Gtk.AccessibleRole`` or its nick (``"button"``,
``"checkbox"``, ``"toggle-button"``, ``"spin-button"``, ``"list-item"``,
…). Under GTK 4.22 an ``Adw.*Row`` and a ``Gtk.ListBoxRow`` are
``list-item``, and a ``Gtk.Scale`` or ``Gtk.DrawingArea`` is
``generic``, so never search for ``slider``.

**Reachable** means the control and every widget above it, up to the
window, are visible and child-visible: a ``Gtk.Stack`` hides its other
pages that way, and a closed popover is not visible. Tests never present
a window (``DISPLAY=:0`` may be someone's desktop), so the window itself
is not checked.

**Driving.** :func:`click`, :func:`toggle` and :func:`set_value` refuse
(with :class:`NotUsable`, an ``AssertionError``) a control a person could
not use: unreachable or insensitive. ``Gtk.Widget.activate()`` alone is
not trusted: it returns True on an insensitive button.

**Background work.** A test that starts a page's worker threads (opening
a file in the Edit pane, a live preview) waits for them before it ends,
so none of that work runs inside a later test:
:func:`finish_work_before_cleanup` (or :func:`wait_for_workers`) does
it (issue #403).

Issue: https://github.com/NRC2021/densilume/issues/254
Issue: https://github.com/NRC2021/densilume/issues/384
Issue: https://github.com/NRC2021/densilume/issues/403

Run the tests that use it from the repo root, e.g.:

    GTK_A11Y=none python3 -m unittest tests.test_gui_harness tests.test_shortcuts -v
"""

import sys
import threading
import time


class NotUsable(AssertionError):
    """A test tried to use a control a person could not use."""


def _gtk():
    import gi

    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    from gi.repository import Adw, GLib, Gtk

    return Adw, GLib, Gtk


def _types(module, *names):
    """The classes ``module`` has under ``names`` (older libadwaita lacks some)."""
    return tuple(getattr(module, name) for name in names if hasattr(module, name))


def role_of(role):
    """``role`` as a ``Gtk.AccessibleRole``; accepts the enum or its nick."""
    _adw, _glib, gtk = _gtk()
    if isinstance(role, gtk.AccessibleRole):
        return role
    if isinstance(role, str):
        # The nick "toggle-button" is the member TOGGLE_BUTTON.
        value = getattr(gtk.AccessibleRole, role.upper().replace("-", "_"), None)
        if isinstance(value, gtk.AccessibleRole) and value.value_nick == role:
            return value
    raise ValueError(f"not an accessible role: {role!r}")


# --- walking and naming ---------------------------------------------------


def walk(root):
    """Yield ``root`` and every widget below it, depth first."""
    yield root
    child = root.get_first_child()
    while child is not None:
        yield from walk(child)
        child = child.get_next_sibling()


def _strip_mnemonic(text):
    return text.replace("__", "\0").replace("_", "").replace("\0", "_")


def _own_text(widget):
    """The text a control shows as its label, or None."""
    adw, _glib, gtk = _gtk()
    text = None
    if isinstance(widget, gtk.Label):
        text = widget.get_text()  # markup and mnemonic already removed
    elif isinstance(widget, (gtk.Button, gtk.CheckButton, gtk.MenuButton)):
        text = widget.get_label()
        if text and widget.get_use_underline():
            text = _strip_mnemonic(text)
    elif isinstance(widget, adw.PreferencesRow):
        text = widget.get_title()
        if text and widget.get_use_underline():
            text = _strip_mnemonic(text)
    return text or None


def _row_of_built_in_control(widget):
    """The Adw row whose built-in control ``widget`` is, or None."""
    adw, _glib, gtk = _gtk()
    for control_type, row_names in (
        (gtk.SpinButton, ("SpinRow",)),
        (gtk.Switch, ("SwitchRow",)),
        (gtk.Text, ("EntryRow",)),
    ):
        if isinstance(widget, control_type):
            for row_type in _types(adw, *row_names):
                row = widget.get_ancestor(row_type)
                if row is not None:
                    return row
    return None


def accessible_name(widget):
    """The name a screen reader would announce for ``widget``, or None."""
    from studio.ui.a11y import accessible_label

    recorded = accessible_label(widget)
    if recorded:
        return recorded
    own = _own_text(widget)
    if own:
        return own
    row = _row_of_built_in_control(widget)
    if row is not None:
        return row.get_title() or None
    return None


def _text_controls():
    """The widget types that can show words of their own (issue #384)."""
    adw, _glib, gtk = _gtk()
    return (
        gtk.Button,  # also toggle and link buttons
        gtk.CheckButton,
        gtk.MenuButton,
        gtk.Expander,
        gtk.ListBoxRow,  # also every Adw preferences row
    ) + _types(adw, "SplitButton")


def _value_controls():
    """Controls that show a value, never a label of their own."""
    _adw, _glib, gtk = _gtk()
    return (gtk.DropDown, gtk.Range, gtk.SpinButton, gtk.Editable, gtk.Switch)


def is_control(widget):
    """True when ``widget`` is a control a person can use (issue #257).

    A control is a widget that shows words of its own (a button, toggle
    or link button, check box, menu button, split button, expander,
    ``Adw`` preferences row or list-box row) or a value (a slider,
    number field, dropdown, switch or entry). A ``Gtk.Label`` is text,
    not a control. The pieces GTK builds inside one control (a number
    field's - and + buttons) are widgets of these types too; the control
    census (``tests/reachability/census.py``) leaves them out.
    """
    return isinstance(widget, _text_controls() + _value_controls())


def _first_shown_label(widget):
    """The text of the first shown label inside ``widget``, or None.

    Popovers and nested controls are skipped: their words belong to
    them, not to ``widget``.
    """
    _adw, _glib, gtk = _gtk()
    nested = (gtk.Popover,) + _text_controls() + _value_controls()
    child = widget.get_first_child()
    while child is not None:
        if child.get_visible() and not isinstance(child, nested):
            if isinstance(child, gtk.Label):
                if child.get_text():
                    return child.get_text()
            else:
                found = _first_shown_label(child)
                if found:
                    return found
        child = child.get_next_sibling()
    return None


def shown_text(widget):
    """The words a control shows on screen, or None (issue #384).

    A control here is a button (plain, toggle or link), check box, menu
    button, split button, expander, ``Adw`` preferences row or list-box
    row. Its words are the first of:

    1. its own label or row title, as :func:`accessible_name` reads it
       (mnemonic underscores removed);
    2. when its label is a child widget instead (an ``Adw.ButtonContent``,
       or a box holding an icon and a ``Gtk.Label``, as in the sidebar),
       the text of the first shown label inside it. Labels inside a
       popover or a nested control don't count.

    Everything else returns None: a ``Gtk.Label`` is text, not a
    control; sliders, number fields, dropdowns, switches and entries show
    a value; an icon-only button and an untitled row show no words. A
    label that sits beside a control, in a widget of its own, is not
    that control's text.
    """
    adw, _glib, gtk = _gtk()
    if isinstance(widget, gtk.Label) or not isinstance(widget, _text_controls()):
        return None
    text = _own_text(widget)
    if text:
        return text
    if isinstance(widget, gtk.Expander) or isinstance(widget, _types(adw, "SplitButton")):
        text = widget.get_label()
        if text and widget.get_use_underline():
            text = _strip_mnemonic(text)
        return text or None
    if isinstance(widget, adw.PreferencesRow):
        return None  # untitled: whatever it holds is other controls' text
    if isinstance(widget, gtk.MenuButton):
        # A menu button draws its words in the toggle button inside it.
        child = widget.get_first_child()
        while child is not None and not isinstance(child, gtk.Button):
            child = child.get_next_sibling()
        return _first_shown_label(child) if child is not None else None
    return _first_shown_label(widget)


def is_reachable(widget):
    """True when ``widget`` and every ancestor below the window are shown."""
    _adw, _glib, gtk = _gtk()
    current = widget
    while current is not None:
        if isinstance(current, gtk.Window):
            return True  # tests never present a window
        if not (current.get_visible() and current.get_child_visible()):
            return False
        current = current.get_parent()
    return True


def _hidden_by(widget):
    """The first widget (from ``widget`` up) that hides it, for messages."""
    _adw, _glib, gtk = _gtk()
    current = widget
    while current is not None and not isinstance(current, gtk.Window):
        if not current.get_visible():
            return f"{type(current).__name__} is not visible"
        if not current.get_child_visible():
            return f"{type(current).__name__} is not child-visible"
        current = current.get_parent()
    return None


def is_usable(widget):
    """Reachable and sensitive (counting every ancestor's sensitivity)."""
    return is_reachable(widget) and widget.is_sensitive()


def _describe(widget):
    name = accessible_name(widget)
    flags = []
    if not is_reachable(widget):
        flags.append("unreachable")
    if not widget.is_sensitive():
        flags.append("insensitive")
    extra = f" [{', '.join(flags)}]" if flags else ""
    return f"{type(widget).__name__} {name!r}{extra}"


# --- searching ------------------------------------------------------------


def find_all(root, role, name=None, reachable=None):
    """Every widget under ``root`` with ``role`` (and ``name``, when given).

    ``reachable`` filters: True keeps reachable widgets only, False keeps
    unreachable ones only, None keeps both.
    """
    wanted = role_of(role)
    found = []
    for widget in walk(root):
        if widget.get_accessible_role() != wanted:
            continue
        if name is not None and accessible_name(widget) != name:
            continue
        if reachable is not None and is_reachable(widget) != reachable:
            continue
        found.append(widget)
    return found


def find(root, role, name, reachable=True):
    """The one widget under ``root`` with ``role`` and ``name``.

    Raises ``LookupError`` when none or several match, listing every
    widget with that role, so the test's author sees what is there.
    """
    matches = find_all(root, role, name, reachable)
    if len(matches) == 1:
        return matches[0]
    wanted = role_of(role)
    where = {True: "reachable ", False: "unreachable ", None: ""}[reachable]
    candidates = [_describe(widget) for widget in find_all(root, wanted)]
    shown = candidates[:40] + (["…"] if len(candidates) > 40 else [])
    raise LookupError(
        f"{len(matches)} {where}{wanted.value_nick} named {name!r}; "
        f"every {wanted.value_nick} here: {shown}"
    )


def find_labelled(root, role, label, reachable=True):
    """The one widget under ``root`` with ``role`` whose own label is ``label``.

    Finds a control by the words it shows, not by its accessible name:
    #384 changes some names to begin with those words, and a test that
    only needs the control stays right before and after. Raises
    ``LookupError`` like :func:`find`.
    """
    matches = [
        widget
        for widget in find_all(root, role, reachable=reachable)
        if _own_text(widget) == label
    ]
    if len(matches) == 1:
        return matches[0]
    wanted = role_of(role)
    labels = [_own_text(widget) for widget in find_all(root, wanted, reachable=reachable)]
    raise LookupError(
        f"{len(matches)} {wanted.value_nick} labelled {label!r}; "
        f"labels here: {labels[:40]}"
    )


def find_instance(root, cls):
    """The one widget under ``root`` (or ``root`` itself) that is a ``cls``.

    Reaches a page or panel by its public class, e.g. ``ConvertPage``, to
    scope a search or to spy on a public method.
    """
    matches = [widget for widget in walk(root) if isinstance(widget, cls)]
    if len(matches) != 1:
        raise LookupError(f"{len(matches)} {cls.__name__} under {type(root).__name__}")
    return matches[0]


def owner(widget, cls):
    """``widget`` or its nearest ancestor that is a ``cls``, or None."""
    current = widget
    while current is not None and not isinstance(current, cls):
        current = current.get_parent()
    return current


def toplevels(cls=None):
    """Every toplevel window (of type ``cls``, when given).

    Windows the app opens on its own, such as the Preview window, are
    not inside the main window's tree. (A dialog is an
    ``Adw.AlertDialog`` inside its window: use :func:`visible_dialog`.)
    """
    _adw, _glib, gtk = _gtk()
    return [w for w in gtk.Window.list_toplevels() if cls is None or isinstance(w, cls)]


def visible_texts(root):
    """The text of every reachable ``Gtk.Label`` under ``root``, in tree order.

    Row titles, status lines and toasts are all drawn by labels.
    """
    _adw, _glib, gtk = _gtk()
    return [
        widget.get_text()
        for widget in walk(root)
        if isinstance(widget, gtk.Label) and is_reachable(widget)
    ]


def shows_text(root, text):
    """True when a reachable label under ``root`` shows exactly ``text``."""
    return text in visible_texts(root)


# --- feedback: toasts and dialogs (issue #255) ----------------------------


def collect_toasts(widget):
    """Record the toasts ``widget`` and everything inside it raise.

    Returns the list the toast messages are appended to. The app's
    toasts go to the nearest *toast host* (``studio.ui.kit.show_toast``:
    the nearest widget, up through parents and transient parents, with a
    public ``show_toast`` callable); this makes ``widget`` that host, for
    a pane built on its own or a window whose toasts a test reads.
    """
    messages = []
    widget.show_toast = messages.append
    return messages


def banner_texts(root):
    """The text of every error banner shown under ``root``, in tree order.

    An error banner (``studio.ui.kit.ErrorBanner``) is an ``Adw.Banner``
    at the top of a pane; it counts while it is revealed and reachable.
    Its text is the problem followed by the next step.
    """
    adw, _glib, _gtk_module = _gtk()
    return [
        widget.get_title()
        for widget in walk(root)
        if isinstance(widget, adw.Banner)
        and widget.get_revealed()
        and is_reachable(widget)
    ]


def close_banner(root):
    """Click the ``Close`` button of the one error banner shown under ``root``."""
    adw, _glib, _gtk_module = _gtk()
    shown = [
        widget
        for widget in walk(root)
        if isinstance(widget, adw.Banner) and widget.get_revealed() and is_reachable(widget)
    ]
    if len(shown) != 1:
        raise LookupError(f"{len(shown)} error banners shown under {type(root).__name__}")
    click(find(shown[0], "button", "Close"))


def visible_dialog(window):
    """The ``Adw.Dialog`` shown over ``window`` now, or None."""
    return window.get_visible_dialog()


def dialog_texts(dialog):
    """The text of every label in ``dialog``, in tree order.

    A dialog's sheet animates in, so in an unpresented test window its
    contents are never "reachable"; this reads them anyway.
    """
    _adw, _glib, gtk = _gtk()
    return [w.get_text() for w in walk(dialog) if isinstance(w, gtk.Label)]


def respond(dialog, name):
    """Click the response button called ``name`` in an ``Adw.AlertDialog``.

    The button is found by role and name like any control; it may be
    unreachable only because the dialog's sheet is still animating in,
    which never finishes in an unpresented test window.
    """
    button = find(dialog, "button", name, reachable=None)
    if not button.is_sensitive():
        raise NotUsable(f"cannot click {_describe(button)}: it is insensitive")
    button.emit("clicked")
    wait_idle()


# --- driving --------------------------------------------------------------


def _require_usable(widget, action):
    if not is_reachable(widget):
        raise NotUsable(
            f"cannot {action} {_describe(widget)}: {_hidden_by(widget)}"
        )
    if not widget.is_sensitive():
        raise NotUsable(f"cannot {action} {_describe(widget)}: it is insensitive")


def click(widget):
    """Click a button, check box, menu button or activatable row."""
    adw, _glib, gtk = _gtk()
    _require_usable(widget, "click")
    if isinstance(widget, gtk.Button):
        widget.emit("clicked")
    elif isinstance(widget, gtk.CheckButton):
        widget.activate()
    elif isinstance(widget, gtk.MenuButton):
        widget.popup()
    elif isinstance(widget, gtk.ListBoxRow):
        if not widget.get_activatable():
            raise NotUsable(f"cannot click {_describe(widget)}: it is not activatable")
        widget.activate()
    else:
        raise TypeError(f"click() does not know {type(widget).__name__}")


def _switch_types():
    adw, _glib, gtk = _gtk()
    return (gtk.Switch, gtk.CheckButton, gtk.ToggleButton) + _types(adw, "SwitchRow")


def toggle(widget, on):
    """Switch a check box, toggle button or switch on (True) or off (False)."""
    _require_usable(widget, "toggle")
    if not isinstance(widget, _switch_types()):
        raise TypeError(f"toggle() does not know {type(widget).__name__}")
    widget.set_active(bool(on))


def _kind(widget):
    """Which setter/getter pair drives ``widget``."""
    adw, _glib, gtk = _gtk()
    if isinstance(widget, _types(adw, "SpinRow") + (gtk.SpinButton, gtk.Range)):
        return "number"
    if isinstance(widget, (adw.ComboRow, gtk.DropDown)):
        return "choice"
    if isinstance(widget, (adw.EntryRow, gtk.Editable)):
        return "text"
    if isinstance(widget, _switch_types()):
        return "switch"
    raise TypeError(f"no value for {type(widget).__name__}")


def set_value(widget, value):
    """Set a control's value the way its user would.

    Number fields and sliders take a number, combo rows and dropdowns the
    index of a choice, entries a string, and switches, check boxes and
    toggle buttons a bool.
    """
    _require_usable(widget, "set")
    kind = _kind(widget)
    if kind == "number":
        widget.set_value(value)
    elif kind == "choice":
        widget.set_selected(int(value))
    elif kind == "text":
        widget.set_text(str(value))
    else:
        widget.set_active(bool(value))


def value(widget):
    """A control's current value, in the form :func:`set_value` takes."""
    kind = _kind(widget)
    if kind == "number":
        return widget.get_value()
    if kind == "choice":
        return widget.get_selected()
    if kind == "text":
        return widget.get_text()
    return widget.get_active()


# --- the main loop --------------------------------------------------------


def wait_idle(timeout=5.0):
    """Run the default main context until nothing is pending.

    Returns True once idle, False when ``timeout`` seconds pass first.
    """
    _adw, glib, _gtk_module = _gtk()
    context = glib.MainContext.default()
    deadline = time.monotonic() + timeout
    while context.pending():
        if time.monotonic() > deadline:
            return False
        context.iteration(False)
    return True


def wait_until(predicate, timeout=5.0):
    """Run the main loop until ``predicate()`` is true.

    Returns True when it became true, False when ``timeout`` seconds
    passed first. For work that finishes on another thread and reports
    back through ``GLib.idle_add``.
    """
    _adw, glib, _gtk_module = _gtk()
    context = glib.MainContext.default()
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() > deadline:
            return False
        if not context.iteration(False):
            time.sleep(0.002)
    return True


#: Seconds: longer than every debounce timer a page arms (the live
#: preview's, the Edit pane's edits' and the stage histograms', 120 ms
#: each; tests.test_gui_harness checks it), so a timer armed before
#: :func:`wait_for_workers` starts is due once this has passed.
DEBOUNCE_WAIT = 0.15


def running_threads():
    """The threads alive now, for :func:`wait_for_workers` (issue #403)."""
    return frozenset(threading.enumerate())


def _started_since(before):
    return [thread for thread in threading.enumerate() if thread not in before]


def wait_for_workers(before, timeout=10.0, debounce=False):
    """Run the main loop until the work started since ``before`` has landed.

    A page does its slow work (loading a file, counting a histogram,
    rendering a preview) on a worker thread that hands the result back
    through ``GLib.idle_add``, and that result may start more work. A
    test that ends before all of it lands leaves it to run inside a
    later test, against that test's stubs (issue #403).

    ``before`` is :func:`running_threads`, taken before the work began.
    Returns True once every thread started since then has ended and the
    main context has nothing ready to run, False when ``timeout`` seconds
    pass first. A timer that is not due yet is not "ready": with
    ``debounce=True`` the main loop first runs for :data:`DEBOUNCE_WAIT`
    seconds, so a debounce timer still armed fires and its work is
    waited for too.
    """
    _adw, glib, _gtk_module = _gtk()
    context = glib.MainContext.default()
    if debounce:
        wait_until(lambda: False, DEBOUNCE_WAIT)
    return wait_until(
        lambda: not _started_since(before) and not context.pending(), timeout
    )


def finish_work(test_case, before, debounce=False, timeout=10.0):
    """Fail ``test_case`` unless the work started since ``before`` lands.

    :func:`wait_for_workers`, with a failure naming the threads still
    running after ``timeout`` seconds. Call it where the test's stubs are
    still in place: first thing in a ``tearDown`` that stops them, or
    through :func:`finish_work_before_cleanup`.
    """
    if not wait_for_workers(before, timeout, debounce):
        names = ", ".join(thread.name for thread in _started_since(before))
        test_case.fail(
            f"background work still running {timeout} s after the test: "
            f"{names or 'callbacks keep the main loop busy'}"
        )


def finish_work_before_cleanup(test_case, debounce=False, timeout=10.0):
    """Make ``test_case`` wait, as it ends, for the work it starts from now on.

    Registers :func:`finish_work` as a cleanup. Cleanups run last in,
    first out, so call this after the test's patches have registered
    their ``patch.stop``: the work then lands while its stubs are still
    in place.
    """
    test_case.addCleanup(finish_work, test_case, running_threads(), debounce, timeout)


# --- writing tests --------------------------------------------------------


def dump(root, file=None):
    """Print the widget tree under ``root``: type, role, name and state.

    For writing a test: it shows what each control is called and whether
    it is reachable.
    """
    out = file if file is not None else sys.stdout

    def visit(widget, depth):
        role = widget.get_accessible_role().value_nick
        line = f"{'  ' * depth}{type(widget).__name__} <{role}> {accessible_name(widget)!r}"
        if not is_reachable(widget):
            line += " unreachable"
        if not widget.is_sensitive():
            line += " insensitive"
        tooltip = widget.get_tooltip_text()
        if tooltip:
            line += f" tooltip={tooltip[:50]!r}"
        print(line, file=out)
        child = widget.get_first_child()
        while child is not None:
            visit(child, depth + 1)
            child = child.get_next_sibling()

    visit(root, 0)
