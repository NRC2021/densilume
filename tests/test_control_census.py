"""The census of every control before the new main window (issue #257).

#257 moves today's eight panes into four workspaces and a Jobs drawer.
Its test "every legacy control can be reached" compares the new window
with a frozen picture of every control in today's windows,
``tests/reachability/legacy_controls.json``, taken by
``tests/reachability/census.py`` before the swap.

- ``CensusBaselineTests`` (no display): the picture loads; every entry
  has its fields and names a known home (one of today's eight panes, the
  Preview window or the window itself); occurrences count up for
  repeated names; and the picture includes the parts built on first use
  (the Edit pane's Guide, Convert's detected frames and a Preview window
  exposure row).
- ``CensusWalkerTests`` (GUI): on a small window of two fixture panes,
  the walker records each control's home, role, name, words and whether
  it is reachable once its home is shown, numbers repeated names, and
  leaves out the pieces GTK builds inside one control.
- ``UnnamedControlRatchetTests`` (GUI): the real windows may only have
  fewer controls without an accessible name than the picture has (S5:
  every control has an accessible name; this count only goes down).

GUI tests skip without a display. No window is ever presented; adapter
discovery and the startup probes are stubbed, ``subprocess`` is blocked
and ``HOME`` points at a scratch folder.

Issue: https://github.com/NRC2021/densilume/issues/257

Run from the repo root:

    GTK_A11Y=none python3 -m unittest tests.test_control_census -v
"""

import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tests import window_support  # noqa: E402
from tests.reachability import census  # noqa: E402

KNOWN_HOMES = {
    "ScanPage", "LibraryPage", "ConvertPage", "ComparePage", "ExportPage",
    "QueuePage", "CalibrationPage", "EditPage", "PreviewWindow", census.SHELL_HOME,
}


class CensusBaselineTests(unittest.TestCase):
    """The frozen picture of today's controls (no display needed)."""

    @classmethod
    def setUpClass(cls):
        cls.baseline = census.load_baseline()
        cls.entries = cls.baseline["controls"]

    def test_the_baseline_loads_with_every_field(self):
        self.assertTrue(self.baseline["about"])
        self.assertIn("31767522", self.baseline["source"])
        self.assertGreater(len(self.entries), 500)
        for entry in self.entries:
            self.assertEqual(tuple(entry), census.FIELDS, entry)
            self.assertIsInstance(entry["role"], str)
            self.assertIsInstance(entry["reachable"], bool)
            self.assertNotIn("/tmp/", str(entry["name"]), "a scratch path was kept")

    def test_every_entry_names_a_known_home_and_every_home_has_entries(self):
        homes = {entry["home"] for entry in self.entries}
        self.assertEqual(homes - KNOWN_HOMES, set(), "an entry names an unknown home")
        self.assertEqual(KNOWN_HOMES - homes, set(), "a home has no controls")

    def test_repeated_names_count_up_in_order(self):
        seen = {}
        for entry in self.entries:
            key = (entry["home"], entry["role"], entry["name"])
            seen[key] = seen.get(key, 0) + 1
            self.assertEqual(entry["occurrence"], seen[key], entry)

    def test_the_parts_built_on_first_use_are_in_it(self):
        def has(home, role, name):
            return any(
                (entry["home"], entry["role"], entry["name"]) == (home, role, name)
                for entry in self.entries
            )

        self.assertTrue(has("EditPage", "toggle-button", "Guide"))
        self.assertTrue(has("ConvertPage", "button", "Convert Selected Frames"))
        self.assertTrue(
            any(
                entry["home"] == "PreviewWindow"
                and str(entry["words"]).startswith("Exposure 1 — ")
                for entry in self.entries
            ),
            "the Preview window's exposure row is missing",
        )
        # The sidebar the new shell replaces is recorded too.
        self.assertTrue(has(census.SHELL_HOME, "list-item", "Scan pane"))


@unittest.skipUnless(window_support.GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class CensusWalkerTests(unittest.TestCase):
    """The walker, on a small window of two fixture panes."""

    @classmethod
    def setUpClass(cls):
        cls.Gtk = window_support.require_display()

    def test_the_walker_records_each_control_and_its_reachability(self):
        from gi.repository import Gtk
        from studio.ui.a11y import set_accessible_label

        class PaneA(Gtk.Box):
            pass

        class PaneB(Gtk.Box):
            pass

        window = Gtk.Window()
        self.addCleanup(window.destroy)
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        outer.append(Gtk.Button(label="Shell"))
        stack = Gtk.Stack()
        outer.append(stack)
        window.set_child(outer)

        pane_a, pane_b = PaneA(), PaneB()
        stack.add_named(pane_a, "a")
        stack.add_named(pane_b, "b")
        pane_a.append(Gtk.Button(label="Go"))
        hidden = Gtk.Button(label="Hidden")
        hidden.set_visible(False)
        pane_a.append(hidden)
        pane_a.append(Gtk.Label(label="Text is not a control"))
        amount = Gtk.SpinButton.new_with_range(0, 10, 1)
        set_accessible_label(amount, "Amount")
        pane_a.append(amount)  # its - and + buttons and its text are parts of it
        more = Gtk.MenuButton(label="More")
        popover = Gtk.Popover()
        popover.set_child(Gtk.Button(label="Inside"))
        more.set_popover(popover)
        pane_a.append(more)  # its own toggle button is a part of it
        choice = Gtk.DropDown.new_from_strings(["x", "y"])
        set_accessible_label(choice, "Choice")
        pane_a.append(choice)  # its list popover is a part of it
        pane_b.append(Gtk.Button(label="Go"))
        pane_b.append(Gtk.Button(label="Go"))
        pane_b.append(Gtk.CheckButton(label="Tick"))

        shown = []

        def show(home):
            shown.append(type(home).__name__)
            stack.set_visible_child(home)

        entries = census.collect((window,), (PaneA, PaneB), show=show)
        self.assertEqual(shown, ["PaneA", "PaneB"])
        self.assertEqual(
            [tuple(entry[field] for field in census.FIELDS) for entry in entries],
            [
                ("Window", "button", "Shell", "Shell", True, 1),
                ("PaneA", "button", "Go", "Go", True, 1),
                ("PaneA", "button", "Hidden", "Hidden", False, 1),
                ("PaneA", "spin-button", "Amount", None, True, 1),
                ("PaneA", "button", "More", "More", True, 1),
                ("PaneA", "button", "Inside", "Inside", False, 1),
                ("PaneA", "combo-box", "Choice", None, True, 1),
                ("PaneB", "button", "Go", "Go", True, 1),
                ("PaneB", "button", "Go", "Go", True, 2),
                ("PaneB", "checkbox", "Tick", "Tick", True, 1),
            ],
        )
        self.assertEqual(census.unnamed_count(entries), 0)

    def test_a_scratch_path_is_written_as_a_placeholder(self):
        from gi.repository import Gtk

        window = Gtk.Window()
        self.addCleanup(window.destroy)
        window.set_child(Gtk.Button(label="/tmp/opencode/pn-x/roll.tif"))
        entries = census.collect((window,), (), scratch=("/tmp/opencode/pn-x",))
        self.assertEqual(entries[0]["name"], "<scratch>/roll.tif")
        self.assertEqual(entries[0]["words"], "<scratch>/roll.tif")


@unittest.skipUnless(window_support.GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class UnnamedControlRatchetTests(unittest.TestCase):
    """S5: the count of controls without an accessible name only goes down."""

    @classmethod
    def setUpClass(cls):
        cls.Gtk = window_support.require_display()

    def test_the_count_of_controls_without_a_name_may_only_fall(self):
        entries, _window, _preview = census.live_census(self)
        before = census.unnamed_count(census.load_baseline()["controls"])
        now = census.unnamed_count(entries)
        unnamed = [
            f"{entry['home']}: {entry['role']} {entry['words']!r}"
            for entry in entries
            if entry["name"] is None
        ]
        self.assertLessEqual(
            now,
            before,
            f"{now} controls have no accessible name, more than the {before} of "
            f"tests/reachability/legacy_controls.json: {unnamed}",
        )


if __name__ == "__main__":
    unittest.main()
