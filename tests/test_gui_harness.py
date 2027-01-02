"""The GUI test harness finds controls by role and accessible name (issue #254).

``tests/gui_harness.py`` lets GUI tests reach controls the way a person
and a screen reader do, without a page's private attributes. These tests
check the harness itself on small widget trees: how it names controls,
which words it says a control shows (``ShownTextTests``, issue #384),
that an ambiguous or empty search raises, that it refuses a control a
person could not use (hidden or insensitive), how it sets and reads
values, and that its main-loop waits return, including the wait for a
page's worker threads (``WorkerWaitTests``, issue #403). ``StartScanTests`` builds
the real main window, as the shortcut and settings tests do, and finds
the Start Scan button by its role and name.

GUI tests (skipped without a display). No window is ever presented.
Adapter discovery and the startup probes are stubbed, so no scanner and
no installed converter is touched.

Issue: https://github.com/NRC2021/densilume/issues/254
Issue: https://github.com/NRC2021/densilume/issues/384
Issue: https://github.com/NRC2021/densilume/issues/403

Run from the repo root:

    GTK_A11Y=none python3 -m unittest tests.test_gui_harness -v
"""

import importlib
import io
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tests import gui_harness as harness  # noqa: E402
from tests import window_support  # noqa: E402

_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None


def _gtk_available() -> bool:
    try:
        import gi

        gi.require_version("Gtk", "4.0")
        gi.require_version("Adw", "1")
        return True
    except Exception:
        return False


GTK_AVAILABLE = _gtk_available()


class _GtkCase(unittest.TestCase):
    """Skips without a usable display; gives each test Gtk, Adw and GLib."""

    @classmethod
    def setUpClass(cls):
        from gi.repository import Adw, GLib, Gtk

        if not Gtk.init_check():
            raise unittest.SkipTest("no display available for GUI tests")
        try:
            Gtk.Window()  # canary: some setups pass init_check but fail here
        except RuntimeError as exc:
            raise unittest.SkipTest(f"display unusable: {exc}")
        cls.Adw = Adw
        cls.GLib = GLib
        cls.Gtk = Gtk
        cls.a11y = importlib.import_module("studio.ui.a11y")

    def box(self, *children):
        box = self.Gtk.Box(orientation=self.Gtk.Orientation.VERTICAL)
        for child in children:
            box.append(child)
        return box

    def named_button(self, label, name):
        button = self.Gtk.Button(label=label)
        self.a11y.set_accessible_label(button, name)
        return button


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class AccessibleNameTests(_GtkCase):
    """What :func:`gui_harness.accessible_name` calls a control."""

    def test_the_recorded_name_comes_before_the_visible_label(self):
        button = self.named_button("Start Scan", "Start scan")
        self.assertEqual(harness.accessible_name(button), "Start scan")

    def test_the_visible_label_is_the_name_when_none_is_recorded(self):
        self.assertEqual(harness.accessible_name(self.Gtk.Button(label="Refresh")), "Refresh")
        self.assertEqual(
            harness.accessible_name(self.Gtk.CheckButton(label="Generate contact sheet")),
            "Generate contact sheet",
        )
        self.assertEqual(harness.accessible_name(self.Gtk.Label(label="Not selected")), "Not selected")

    def test_mnemonic_underscores_are_not_part_of_the_name(self):
        button = self.Gtk.Button(label="_Open Files…", use_underline=True)
        self.assertEqual(harness.accessible_name(button), "Open Files…")
        plain = self.Gtk.Button(label="NAME_001")  # no mnemonic: kept as written
        self.assertEqual(harness.accessible_name(plain), "NAME_001")

    def test_a_row_is_named_by_its_title(self):
        row = self.Adw.ActionRow(title="Save to…")
        self.assertEqual(harness.accessible_name(row), "Save to…")
        combo = self.Adw.ComboRow(title="Resolution")
        self.assertEqual(harness.accessible_name(combo), "Resolution")

    def test_a_rows_built_in_control_is_named_by_the_row(self):
        spin_row = self.Adw.SpinRow.new_with_range(0, 100, 1)
        spin_row.set_title("Radius")
        switch_row = self.Adw.SwitchRow(title="Raw archive")
        entry_row = self.Adw.EntryRow(title="Batch name (optional)")
        rows = self.Gtk.ListBox()
        for row in (spin_row, switch_row, entry_row):
            rows.append(row)
        root = self.box(rows)

        spin = harness.find(root, self.Gtk.AccessibleRole.SPIN_BUTTON, "Radius")
        self.assertIs(harness.owner(spin, self.Adw.SpinRow), spin_row)
        switch = harness.find(root, self.Gtk.AccessibleRole.SWITCH, "Raw archive")
        self.assertIs(harness.owner(switch, self.Adw.SwitchRow), switch_row)
        text = harness.find(root, self.Gtk.AccessibleRole.TEXT_BOX, "Batch name (optional)")
        self.assertIs(harness.owner(text, self.Adw.EntryRow), entry_row)

    def test_a_tooltip_is_never_a_name(self):
        button = self.Gtk.Button(icon_name="edit-undo-symbolic")
        button.set_tooltip_text("Undo the last change")
        self.assertIsNone(harness.accessible_name(button))
        with self.assertRaises(LookupError):
            harness.find(self.box(button), "button", "Undo the last change")


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class ShownTextTests(_GtkCase):
    """The words :func:`gui_harness.shown_text` says a control shows (issue #384)."""

    def row_box(self, *children):
        box = self.Gtk.Box(orientation=self.Gtk.Orientation.HORIZONTAL)
        for child in children:
            box.append(child)
        return box

    def icon(self, name):
        return self.Gtk.Image.new_from_icon_name(name)

    def test_a_controls_own_label_or_title(self):
        shown = harness.shown_text
        self.assertEqual(shown(self.Gtk.Button(label="Start Scan")), "Start Scan")
        self.assertEqual(
            shown(self.Gtk.Button(label="_Open Files…", use_underline=True)), "Open Files…"
        )
        self.assertEqual(shown(self.Gtk.ToggleButton(label="After")), "After")
        self.assertEqual(shown(self.Gtk.CheckButton(label="Use master levels")), "Use master levels")
        self.assertEqual(shown(self.Gtk.MenuButton(label="Sensitivity: 50")), "Sensitivity: 50")
        self.assertEqual(shown(self.Gtk.Expander(label="Densitometer")), "Densitometer")
        self.assertEqual(shown(self.Adw.ComboRow(title="Preview Quality")), "Preview Quality")
        self.assertEqual(
            shown(self.Adw.EntryRow(title="Batch name (optional)")), "Batch name (optional)"
        )

    def test_a_label_drawn_inside_the_control(self):
        """A sidebar row holds an icon and a label; so can a button."""
        row = self.Gtk.ListBoxRow()
        row.set_child(self.row_box(self.icon("scanner-symbolic"), self.Gtk.Label(label="Scan")))
        self.assertEqual(harness.shown_text(row), "Scan")

        button = self.Gtk.Button()
        button.set_child(self.row_box(self.icon("list-add-symbolic"), self.Gtk.Label(label="Add")))
        self.assertEqual(harness.shown_text(button), "Add")

        content = self.Gtk.Button()
        content.set_child(self.Adw.ButtonContent(icon_name="list-add-symbolic", label="Add Files…"))
        self.assertEqual(harness.shown_text(content), "Add Files…")

        menu = self.Gtk.MenuButton()
        menu.set_child(self.Adw.ButtonContent(icon_name="view-more-symbolic", label="Presets"))
        self.assertEqual(harness.shown_text(menu), "Presets")

    def test_a_hidden_label_or_a_nested_controls_label_is_not_the_controls(self):
        hidden = self.Gtk.Label(label="Scanning…")
        hidden.set_visible(False)
        row = self.Gtk.ListBoxRow()
        row.set_child(
            self.row_box(hidden, self.Gtk.Button(label="Remove"), self.Gtk.Label(label="Job 1"))
        )
        self.assertEqual(harness.shown_text(row), "Job 1")

        only_a_button = self.Gtk.ListBoxRow()
        only_a_button.set_child(self.row_box(self.Gtk.Button(label="Remove")))
        self.assertIsNone(harness.shown_text(only_a_button))

    def test_a_popovers_words_are_not_the_menu_buttons(self):
        popover = self.Gtk.Popover()
        popover.set_child(self.Gtk.Button(label="About"))
        menu = self.Gtk.MenuButton(icon_name="open-menu-symbolic")
        menu.set_popover(popover)
        self.assertIsNone(harness.shown_text(menu))

    def test_what_shows_no_words_of_its_own(self):
        shown = harness.shown_text
        self.assertIsNone(shown(self.Gtk.Label(label="Not selected")))  # text, not a control
        self.assertIsNone(shown(self.Gtk.Button(icon_name="edit-undo-symbolic")))
        self.assertIsNone(
            shown(self.Gtk.Scale.new_with_range(self.Gtk.Orientation.HORIZONTAL, 0, 1, 0.1))
        )
        self.assertIsNone(shown(self.Gtk.SpinButton.new_with_range(1, 100, 1)))
        self.assertIsNone(shown(self.Gtk.DropDown.new_from_strings(["RGB", "Red"])))
        self.assertIsNone(shown(self.Gtk.Switch()))
        self.assertIsNone(shown(self.Gtk.Entry()))
        self.assertIsNone(shown(self.Gtk.CheckButton()))
        untitled = self.Adw.ActionRow()
        untitled.add_suffix(self.Gtk.Label(label="/tmp/scan.tiff"))
        self.assertIsNone(shown(untitled))

    def test_a_label_beside_a_control_is_not_its_words(self):
        dropdown = self.Gtk.DropDown.new_from_strings(["Master", "Red"])
        self.row_box(self.Gtk.Label(label="Channel"), dropdown)
        self.assertIsNone(harness.shown_text(dropdown))


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class SearchTests(_GtkCase):
    """:func:`find`, :func:`find_all`, :func:`find_instance` and :func:`owner`."""

    def test_find_returns_the_one_match(self):
        wanted = self.named_button("Start Scan", "Start scan")
        root = self.box(self.Gtk.Button(label="Preview"), wanted)
        self.assertIs(harness.find(root, self.Gtk.AccessibleRole.BUTTON, "Start scan"), wanted)
        self.assertIs(harness.find(root, "button", "Start scan"), wanted)

    def test_the_role_must_match(self):
        root = self.box(self.Gtk.CheckButton(label="Convert"))
        with self.assertRaises(LookupError):
            harness.find(root, "button", "Convert")
        self.assertEqual(len(harness.find_all(root, "checkbox", "Convert")), 1)

    def test_an_ambiguous_search_raises(self):
        root = self.box(self.Gtk.Button(label="Apply"), self.Gtk.Button(label="Apply"))
        with self.assertRaises(LookupError) as caught:
            harness.find(root, "button", "Apply")
        self.assertIn("2 reachable button named 'Apply'", str(caught.exception))

    def test_a_failed_search_lists_what_is_there(self):
        root = self.box(self.Gtk.Button(label="Refresh"), self.named_button("Go", "Start scan"))
        with self.assertRaises(LookupError) as caught:
            harness.find(root, "button", "Start Scan")
        message = str(caught.exception)
        self.assertIn("0 reachable button named 'Start Scan'", message)
        self.assertIn("'Refresh'", message)
        self.assertIn("'Start scan'", message)

    def test_an_unknown_role_is_an_error(self):
        with self.assertRaises(ValueError):
            harness.find(self.box(), "push-button", "Start scan")

    def test_find_all_filters_by_name_and_reachability(self):
        shown = self.Gtk.Button(label="Clear")
        hidden = self.Gtk.Button(label="Clear")
        hidden.set_visible(False)
        root = self.box(shown, hidden, self.Gtk.Button(label="Other"))
        self.assertEqual(len(harness.find_all(root, "button")), 3)
        self.assertEqual(harness.find_all(root, "button", "Clear"), [shown, hidden])
        self.assertEqual(harness.find_all(root, "button", "Clear", reachable=True), [shown])
        self.assertEqual(harness.find_all(root, "button", "Clear", reachable=False), [hidden])
        self.assertIs(harness.find(root, "button", "Clear", reachable=False), hidden)

    def test_find_instance_and_owner_reach_a_pane_by_its_class(self):
        class Pane(self.Gtk.Box):
            pass

        button = self.Gtk.Button(label="Run")
        pane = Pane()
        pane.append(button)
        root = self.box(pane, self.Gtk.Button(label="Elsewhere"))
        self.assertIs(harness.find_instance(root, Pane), pane)
        self.assertIs(harness.owner(button, Pane), pane)
        self.assertIsNone(harness.owner(button, self.Gtk.Stack))

        root.append(Pane())
        with self.assertRaises(LookupError):
            harness.find_instance(root, Pane)

    def test_visible_texts_and_shows_text_see_reachable_labels_only(self):
        hidden = self.Gtk.Label(label="Scanning…")
        hidden.set_visible(False)
        root = self.box(self.Gtk.Label(label="The scanner is busy"), hidden)
        self.assertEqual(harness.visible_texts(root), ["The scanner is busy"])
        self.assertTrue(harness.shows_text(root, "The scanner is busy"))
        self.assertFalse(harness.shows_text(root, "Scanning…"))
        self.assertFalse(harness.shows_text(root, "The scanner"))  # exact text only

    def test_dump_prints_roles_names_and_state(self):
        hidden = self.named_button("Go", "Start scan")
        hidden.set_sensitive(False)
        root = self.box(hidden)
        out = io.StringIO()
        harness.dump(root, file=out)
        self.assertIn("Button <button> 'Start scan' insensitive", out.getvalue())


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class ReachabilityTests(_GtkCase):
    """A control is reachable when nothing above it hides it."""

    def test_a_stack_hides_its_other_pages(self):
        stack = self.Gtk.Stack()
        first = self.Gtk.Button(label="Start Scan")
        second = self.Gtk.Button(label="Convert")
        stack.add_named(self.box(first), "scan")
        stack.add_named(self.box(second), "convert")
        window = self.Gtk.Window()
        self.addCleanup(window.destroy)
        window.set_child(stack)  # never presented

        stack.set_visible_child_name("scan")
        self.assertTrue(harness.is_reachable(first))
        self.assertFalse(harness.is_reachable(second))
        stack.set_visible_child_name("convert")
        self.assertFalse(harness.is_reachable(first))
        self.assertTrue(harness.is_reachable(second))

    def test_a_hidden_ancestor_hides_everything_below_it(self):
        button = self.Gtk.Button(label="Clear")
        inner = self.box(button)
        root = self.box(inner)
        self.assertTrue(harness.is_reachable(button))
        inner.set_visible(False)
        self.assertFalse(harness.is_reachable(button))

    def test_a_closed_popover_is_unreachable(self):
        item = self.Gtk.Button(label="About")
        popover = self.Gtk.Popover()
        popover.set_child(item)
        menu = self.Gtk.MenuButton()
        menu.set_popover(popover)
        root = self.box(menu)
        self.assertIs(harness.find(root, "button", "About", reachable=False), item)


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class DrivingTests(_GtkCase):
    """:func:`click`, :func:`toggle`, :func:`set_value` and :func:`value`."""

    def test_click_runs_the_buttons_handler(self):
        button = self.Gtk.Button(label="Convert")
        clicks = []
        button.connect("clicked", lambda _b: clicks.append(1))
        self.box(button)
        harness.click(button)
        self.assertEqual(clicks, [1])

    def test_an_unreachable_control_is_refused(self):
        button = self.Gtk.Button(label="Convert")
        clicks = []
        button.connect("clicked", lambda _b: clicks.append(1))
        holder = self.box(button)
        holder.set_visible(False)
        with self.assertRaises(harness.NotUsable) as caught:
            harness.click(button)
        self.assertIn("Box is not visible", str(caught.exception))
        self.assertEqual(clicks, [])

    def test_an_insensitive_control_is_refused(self):
        """Even though ``Gtk.Widget.activate()`` would report success."""
        button = self.Gtk.Button(label="Start Scan")
        clicks = []
        button.connect("clicked", lambda _b: clicks.append(1))
        holder = self.box(button)
        button.set_sensitive(False)
        with self.assertRaises(harness.NotUsable):
            harness.click(button)
        button.set_sensitive(True)
        holder.set_sensitive(False)  # an insensitive parent counts too
        with self.assertRaises(harness.NotUsable):
            harness.click(button)
        with self.assertRaises(harness.NotUsable):
            harness.set_value(button, 1)
        self.assertEqual(clicks, [])

    def test_toggle_and_set_value_refuse_what_a_person_cannot_use(self):
        check = self.Gtk.CheckButton(label="Generate contact sheet")
        self.box(check)
        check.set_sensitive(False)
        with self.assertRaises(harness.NotUsable):
            harness.toggle(check, True)
        with self.assertRaises(harness.NotUsable):
            harness.set_value(check, True)
        self.assertFalse(check.get_active())

    def test_click_a_row_only_when_it_is_activatable(self):
        row = self.Adw.ActionRow(title="Choose destination…")
        activated = []
        row.connect("activated", lambda _r: activated.append(1))
        group = self.Gtk.ListBox()
        group.append(row)
        with self.assertRaises(harness.NotUsable):
            harness.click(row)
        row.set_activatable(True)
        harness.click(row)
        self.assertEqual(activated, [1])

    def test_toggle_switches_check_boxes_toggle_buttons_and_switches(self):
        check = self.Gtk.CheckButton(label="stub negpy")
        toggle_button = self.Gtk.ToggleButton(label="Beginner")
        switch = self.Gtk.Switch()
        self.box(check, toggle_button, switch)
        for widget in (check, toggle_button, switch):
            harness.toggle(widget, True)
            self.assertTrue(harness.value(widget))
            harness.toggle(widget, False)
            self.assertFalse(harness.value(widget))
        with self.assertRaises(TypeError):
            harness.toggle(self.Gtk.Button(label="Not a switch"), True)

    def test_set_value_dispatches_on_the_kind_of_control(self):
        spin = self.Gtk.SpinButton.new_with_range(1, 100, 1)
        spin_row = self.Adw.SpinRow.new_with_range(0, 10, 1)
        combo_row = self.Adw.ComboRow(title="Resolution")
        combo_row.set_model(self.Gtk.StringList.new(["400 dpi", "800 dpi", "1600 dpi"]))
        dropdown = self.Gtk.DropDown.new_from_strings(["RGB", "Red", "Green"])
        entry_row = self.Adw.EntryRow(title="Batch name (optional)")
        entry = self.Gtk.Entry()
        switch_row = self.Adw.SwitchRow(title="Raw archive")
        rows = self.Gtk.ListBox()
        for row in (spin_row, combo_row, entry_row, switch_row):
            rows.append(row)
        self.box(spin, dropdown, entry, rows)

        for widget, new in (
            (spin, 80),
            (spin_row, 7),
            (combo_row, 2),
            (dropdown, 1),
            (entry_row, "Band-2026"),
            (entry, "roll 12"),
            (switch_row, True),
        ):
            with self.subTest(widget=type(widget).__name__):
                harness.set_value(widget, new)
                self.assertEqual(harness.value(widget), new)
        with self.assertRaises(TypeError):
            harness.value(self.Gtk.Label(label="no value"))


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class MainLoopTests(_GtkCase):
    """:func:`wait_idle` and :func:`wait_until` return."""

    def test_wait_idle_runs_pending_callbacks_and_returns(self):
        ran = []
        self.GLib.idle_add(lambda: ran.append(1) and False)
        self.assertTrue(harness.wait_idle())
        self.assertEqual(ran, [1])

    def test_wait_idle_gives_up_at_its_deadline(self):
        source = self.GLib.idle_add(lambda: True)  # never goes idle
        self.addCleanup(self.GLib.source_remove, source)
        self.assertFalse(harness.wait_idle(timeout=0.05))

    def test_wait_until_returns_when_the_condition_holds(self):
        state = []
        self.GLib.timeout_add(10, lambda: state.append("done") and False)
        self.assertTrue(harness.wait_until(lambda: state == ["done"], timeout=5))

    def test_wait_until_gives_up_at_its_deadline(self):
        self.assertFalse(harness.wait_until(lambda: False, timeout=0.05))


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class WorkerWaitTests(_GtkCase):
    """:func:`wait_for_workers` lets a page's background work land (issue #403)."""

    def start(self, target):
        thread = threading.Thread(target=target, name="harness-test-worker", daemon=True)
        thread.start()
        return thread

    def start_blocked(self):
        """A worker that runs until the test ends."""
        release = threading.Event()
        thread = self.start(lambda: release.wait(5))
        self.addCleanup(thread.join, 5)
        self.addCleanup(release.set)  # runs first: cleanups are last in, first out

    def test_it_waits_for_a_worker_and_the_work_it_hands_back(self):
        """A load that hands back a result which starts a second worker."""
        landed = []

        def second():
            self.GLib.idle_add(lambda: landed.append("second") and False)

        def first_landed():
            landed.append("first")
            self.start(second)
            return False

        def first():
            time.sleep(0.05)  # still working when the wait begins
            self.GLib.idle_add(first_landed)

        before = harness.running_threads()
        self.start(first)
        self.assertTrue(harness.wait_for_workers(before))
        self.assertEqual(landed, ["first", "second"])
        self.assertEqual(harness.running_threads() - before, set())

    def test_threads_already_running_are_not_waited_for(self):
        self.start_blocked()
        self.assertTrue(harness.wait_for_workers(harness.running_threads(), timeout=1))

    def test_it_gives_up_at_its_deadline(self):
        before = harness.running_threads()
        self.start_blocked()
        self.assertFalse(harness.wait_for_workers(before, timeout=0.05))

    def test_debounce_waits_out_a_timer_armed_before_it(self):
        fired = []
        before = harness.running_threads()
        self.GLib.timeout_add(120, lambda: fired.append(1) and False)
        self.assertTrue(harness.wait_for_workers(before, debounce=True))
        self.assertEqual(fired, [1])

    def test_debounce_wait_outlasts_every_page_debounce(self):
        from studio.ui import edit_page, live_preview, stage_histograms

        longest = max(
            live_preview.DEBOUNCE_MS,
            edit_page.EDIT_DEBOUNCE_MS,
            stage_histograms.DEBOUNCE_MS,
        )
        self.assertGreater(harness.DEBOUNCE_WAIT * 1000, longest)

    def test_finish_work_fails_and_names_the_thread_still_running(self):
        before = harness.running_threads()
        self.start_blocked()
        with self.assertRaises(AssertionError) as raised:
            harness.finish_work(self, before, timeout=0.05)
        self.assertIn("harness-test-worker", str(raised.exception))


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class StartScanTests(_GtkCase):
    """Finds ``Start Scan`` in the real window by role and name (acceptance box 1).

    The window is built as the shortcut and settings tests build it: no
    application, stubbed adapters and startup probes, scratch settings.
    """

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pn-harness-tests-", dir=_SCRATCH_BASE)).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        fake_adapters = lambda: [
            SimpleNamespace(name=name, description=f"stub {name}", is_available=lambda: True)
            for name in ("negpy", "darktable", "negative_vibes", "minilab", "filmscankit")
        ]
        import studio.ui.convert_page as convert_module
        import studio.ui.queue_page as queue_module

        for module in (convert_module, queue_module):
            patcher = mock.patch.object(module, "get_all_adapters", fake_adapters)
            patcher.start()
            self.addCleanup(patcher.stop)

        from studio.settings import Settings
        from studio.ui.window import StudioWindow
        from tests.startup_support import stub_startup_probes, wait_for_startup

        stub_startup_probes(self)
        self.window = StudioWindow(settings=Settings(path=self.tmp / "settings.json"))
        self.addCleanup(self.window.destroy)
        self.assertTrue(wait_for_startup(self.window), "startup never finished")

    def test_finds_start_scan_by_role_and_name(self):
        from studio.ui.scan_page import ScanPage

        button = harness.find(self.window, self.Gtk.AccessibleRole.BUTTON, "Start Scan")
        self.assertEqual(button.get_label(), "Start Scan")
        self.assertIs(
            harness.owner(button, ScanPage), harness.find_instance(self.window, ScanPage)
        )
        # No scanner is stubbed, so the readiness gate holds it shut.
        self.assertFalse(harness.is_usable(button))
        with self.assertRaises(harness.NotUsable):
            harness.click(button)

    def test_start_scan_is_unreachable_on_another_pane(self):
        from studio.ui.convert_page import ConvertPage

        window_support.show_home(self.window, ConvertPage)
        with self.assertRaises(LookupError):
            harness.find(self.window, "button", "Start Scan")
        self.assertIsNotNone(harness.find(self.window, "button", "Start Scan", reachable=False))


if __name__ == "__main__":
    unittest.main()
