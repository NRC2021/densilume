"""Issue #257 — every control of the old window can still be reached (the S5 test).

#257 moves today's eight panes into four workspaces and a Jobs drawer.
``tests/reachability/legacy_controls.json`` is the census of every
control before the move (Block 1). This test builds the new window and
checks the census against it:

- ``LegacyControlsReachableTests`` — #257's Tests box "every legacy
  control can be reached". Each census entry's home is shown through the
  window's public actions (``tests/reachability/homes.py``); the control
  must then be found under its home, with its role and its old name or
  its new one, and be reachable wherever it was reachable before. A
  control may be retired only by a ``Removed`` row of the label map that
  names the issue removing it.
- ``ShellControlsNamedTests`` — S5's "every control has an accessible
  name": every control of the new shell (the header, both switchers, the
  view switches, the Jobs drawer and the status bar) has a name that
  begins with the words it shows (#384).
- ``MenuItemsTests`` — the ``Menu`` button's menu holds About and Quit,
  with their actions (GTK builds menu items from the model, so the
  harness cannot walk them).
- ``LabelMapTests`` — headless: how the label map's Changed table is
  read (only labels in backticks; a control passes under its old OR its
  new name, Luz 2027-01-01; a ``Removed`` row must name its issue), and
  the comparison on small made-up censuses.

The label map is ``docs/plans/gui-redesign.md`` ("Changed labels"). The
windows are built as ``tests/window_support.py`` builds them: stubbed
probes, adapters, ``HOME`` and ``subprocess``, no scanner, no installed
tool. Runs at the window's default size, without allocating; #258
extends the file to every layout and screen size.

Issue: https://github.com/NRC2021/densilume/issues/257

Run from the repo root:

    GTK_A11Y=none python3 -m unittest tests.test_reachability -v

or headless, as CI does:

    xvfb-run -a python3 -m unittest tests.test_reachability -v
"""

import re
import sys
import unittest
from collections import defaultdict
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tests import gui_harness as harness  # noqa: E402
from tests import window_support  # noqa: E402
from tests.reachability import census, homes  # noqa: E402

LABEL_MAP = REPO_ROOT / "docs" / "plans" / "gui-redesign.md"
_SPAN = re.compile(r"`([^`]+)`")


def parse_label_map(text):
    """The label map's Changed table: ``(renames, removed)``.

    ``renames`` maps an old label to its new labels; ``removed`` maps a
    retired label to the issue that removes it. Only labels in backticks
    count. Raises ``ValueError`` for a row with no label in backticks or
    a ``Removed`` row that names no issue.
    """
    if "### Changed labels" not in text:
        raise ValueError("the label map has no 'Changed labels' table")
    section = text.split("### Changed labels", 1)[1].split("\n### ", 1)[0]
    renames, removed = {}, {}
    for line in section.splitlines():
        line = line.strip()
        if not line.startswith("|") or set(line) <= set("|- "):
            continue
        cells = [cell.strip() for cell in line.strip("|").split("|")]
        if cells[0] == "Old label":
            continue
        olds = _SPAN.findall(cells[0])
        if not olds:
            raise ValueError(f"a Changed row with no label in backticks: {line}")
        new_cell = cells[1] if len(cells) > 1 else ""
        if new_cell.startswith("Removed"):
            issue = re.search(r"#(\d+)", new_cell)
            if issue is None:
                raise ValueError(f"a Removed row that names no issue: {line}")
            for old in olds:
                removed[old] = int(issue.group(1))
        else:
            for old in olds:
                renames.setdefault(old, set()).update(_SPAN.findall(new_cell))
    return renames, removed


def lost_controls(baseline, live, renames, removed, named_since=None):
    """One line per legacy control the live windows no longer offer; empty when none.

    ``baseline`` and ``live`` are census entries (``census.FIELDS``). A
    baseline control is found by its home and role and its old name or
    a new one from ``renames``; each live control answers for one
    baseline control at most. It must be reachable if it was. Controls
    whose name ``removed`` lists are retired. ``named_since`` maps
    ``(home, role, occurrence)`` of an unnamed control to ``(name,
    issue)`` when an issue gave it a name.
    """
    named_since = named_since or {}
    live_by = defaultdict(list)
    for entry in live:
        live_by[(entry["home"], entry["role"], entry["name"])].append(entry)
    wanted = defaultdict(list)  # (home, role, exact name, names) -> [baseline entries]
    for entry in baseline:
        home, role, name = entry["home"], entry["role"], entry["name"]
        if name in removed:
            continue
        if name is None and (home, role, entry["occurrence"]) in named_since:
            new_name = named_since[(home, role, entry["occurrence"])][0]
            wanted[(home, role, new_name, (new_name,))].append(entry)
            continue
        names = (name, *sorted(renames.get(name, ())))
        wanted[(home, role, name, names)].append(entry)

    used = set()
    problems = []
    for (home, role, name, names), entries in wanted.items():
        pool = [
            match
            for candidate in names
            for match in live_by.get((home, role, candidate), ())
            if id(match) not in used
        ]
        pool.sort(key=lambda match: (match["name"] != name, not match["reachable"]))
        chosen = pool[: len(entries)]
        used.update(id(match) for match in chosen)
        shown = "/".join(repr(candidate) for candidate in names)
        if len(chosen) < len(entries):
            problems.append(
                f"{home}: {role} {shown} is lost: {len(entries)} before, {len(chosen)} now"
            )
            continue
        was_reachable = sum(1 for entry in entries if entry["reachable"])
        is_reachable = sum(1 for match in chosen if match["reachable"])
        if is_reachable < was_reachable:
            problems.append(
                f"{home}: {role} {shown} can no longer be reached: {was_reachable} reachable "
                f"before, {is_reachable} now"
            )
    return problems


def live_windows(test_case):
    """``(census entries, window, preview)`` of the new windows, homes shown by ``homes.show``."""
    tmp = window_support.isolate(test_case, prefix="pn-reachability-")
    window = window_support.build_window(test_case, tmp)
    preview = window_support.build_on_first_use(test_case, window, tmp)

    def show(home):
        if home.get_root() is window:
            homes.show(window, type(home).__name__)
            harness.wait_idle()

    entries = census.collect(
        (window, preview), window_support.home_classes(), show=show, scratch=(tmp,)
    )
    return entries, window, preview


class LabelMapTests(unittest.TestCase):
    """How the label map is read, and the comparison (no display needed)."""

    TABLE = (
        "### Changed labels\n\n"
        "| Old label | New label | Where |\n"
        "|---|---|---|\n"
        "| `Open in Edit` | `Open in Develop` | Library |\n"
        "| `Scan pane` (sidebar row) | Removed (#257) | The sidebar |\n"
        "| `Ctrl+W` | Kept key, new meaning | Shortcut key |\n"
        "\n### New labels\n"
    )

    def entry(self, home, role, name, reachable=True, occurrence=1):
        return {
            "home": home, "role": role, "name": name, "words": name,
            "reachable": reachable, "occurrence": occurrence,
        }

    def test_the_real_label_map_reads_and_each_removed_row_names_its_issue(self):
        renames, removed = parse_label_map(LABEL_MAP.read_text())
        for row in ("Scan", "Library", "Convert", "Compare", "Export", "Queue", "Calibration", "Edit"):
            self.assertEqual(removed[f"{row} pane"], 257, f"the {row} pane row")
        self.assertEqual(renames["Open in Edit"], {"Open in Develop"})
        self.assertEqual(renames["Edit Selected Output"], {"Open in Develop"})
        self.assertEqual(renames["Save Edited Copy"], {"Save Picture"})
        self.assertEqual(removed["Save as Preset"], 263)
        self.assertEqual(renames["Ctrl+W"], set())

    def test_only_labels_in_backticks_count(self):
        renames, removed = parse_label_map(self.TABLE)
        self.assertEqual(renames, {"Open in Edit": {"Open in Develop"}, "Ctrl+W": set()})
        self.assertEqual(removed, {"Scan pane": 257})

    def test_a_removed_row_must_name_its_issue(self):
        with self.assertRaises(ValueError):
            parse_label_map(self.TABLE.replace("Removed (#257)", "Removed"))
        with self.assertRaises(ValueError):
            parse_label_map(self.TABLE.replace("`Ctrl+W`", "Ctrl+W"))

    def test_a_control_passes_under_its_old_or_its_new_name(self):
        renames, removed = parse_label_map(self.TABLE)
        baseline = [self.entry("LibraryPage", "button", "Open in Edit")]
        for name in ("Open in Edit", "Open in Develop"):
            with self.subTest(name=name):
                live = [self.entry("LibraryPage", "button", name)]
                self.assertEqual(lost_controls(baseline, live, renames, removed), [])

    def test_a_lost_or_hidden_control_is_named_with_its_old_home(self):
        renames, removed = parse_label_map(self.TABLE)
        baseline = [
            self.entry("LibraryPage", "button", "Refresh"),
            self.entry("ScanPage", "button", "Start Scan"),
            self.entry("StudioWindow", "list-item", "Scan pane"),
        ]
        live = [self.entry("ScanPage", "button", "Start Scan", reachable=False)]
        self.assertEqual(
            lost_controls(baseline, live, renames, removed),
            [
                "LibraryPage: button 'Refresh' is lost: 1 before, 0 now",
                "ScanPage: button 'Start Scan' can no longer be reached: 1 reachable before, 0 now",
            ],
        )

    def test_one_live_control_answers_for_one_legacy_control(self):
        renames = {"Open in Edit": {"Open in Develop"}, "Edit": {"Open in Develop"}}
        baseline = [
            self.entry("ConvertPage", "button", "Open in Edit"),
            self.entry("ConvertPage", "button", "Edit"),
        ]
        live = [self.entry("ConvertPage", "button", "Open in Develop")]
        self.assertEqual(len(lost_controls(baseline, live, renames, {})), 1)

    def test_a_control_named_since_is_found_by_its_new_name(self):
        baseline = [self.entry("StudioWindow", "button", None, occurrence=2)]
        live = [self.entry("StudioWindow", "button", "Menu")]
        named = {("StudioWindow", "button", 2): ("Menu", 257)}
        self.assertEqual(lost_controls(baseline, live, {}, {}, named), [])
        self.assertEqual(len(lost_controls(baseline, live, {}, {})), 1)


@unittest.skipUnless(window_support.GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class LegacyControlsReachableTests(unittest.TestCase):
    """Every control of the old window is found, and reachable where it was."""

    @classmethod
    def setUpClass(cls):
        cls.Gtk = window_support.require_display()

    def test_every_legacy_control_can_be_reached(self):
        baseline = census.load_baseline()["controls"]
        renames, removed = parse_label_map(LABEL_MAP.read_text())
        live, _window, _preview = live_windows(self)
        problems = lost_controls(baseline, live, renames, removed, homes.NAMED_SINCE)
        self.assertEqual(problems, [], "legacy controls lost:\n" + "\n".join(problems))

    def test_every_legacy_home_is_where_the_homes_table_says(self):
        from studio.ui.shell import registry
        from studio.ui.shell.jobs_drawer import JobsDrawer

        baseline_homes = {entry["home"] for entry in census.load_baseline()["controls"]}
        self.assertEqual(baseline_homes - set(homes.HOMES), set(), "a legacy home has no row")
        tmp = window_support.isolate(self, prefix="pn-reachability-homes-")
        window = window_support.build_window(self, tmp)
        for cls in window_support.home_classes()[:-1]:  # the panes; not the Preview window
            home = homes.HOMES[cls.__name__]
            with self.subTest(pane=cls.__name__):
                pane = harness.find_instance(window, cls)
                holders = [
                    workspace_class.id
                    for workspace_class in registry.WORKSPACES
                    if pane.is_ancestor(window.get_workspace(workspace_class.id))
                ]
                if home.kind == "workspace":
                    self.assertEqual(holders, [home.workspace])
                    self.assertEqual(window.get_workspace(home.workspace).view_of(pane), home.view)
                else:
                    self.assertEqual(home.kind, "jobs")
                    self.assertEqual(holders, [])
                    self.assertIsNotNone(harness.owner(pane, JobsDrawer))
                homes.show(window, cls.__name__)
                harness.wait_idle()
                self.assertTrue(harness.is_reachable(pane), "showing its home did not show it")


@unittest.skipUnless(window_support.GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class ShellControlsNamedTests(unittest.TestCase):
    """Every control of the new shell has a name that begins with its words (#384)."""

    EXPECTED = {
        "Capture": 2, "Library": 2, "Develop": 2, "Export": 2,  # header and bottom bar
        "Jobs": 1, "Menu": 1, "Close Jobs": 1,
        "Scan": 1, "Calibration": 1, "Browse": 1, "Compare": 1, "Edit": 1, "Convert": 1,
    }

    @classmethod
    def setUpClass(cls):
        cls.Gtk = window_support.require_display()

    @staticmethod
    def is_libadwaita_back_button(widget):
        """The header bar's own back button (inside ``AdwBackButton``), hidden outside a navigation view."""
        current = widget.get_parent()
        while current is not None:
            if current.__gtype__.name == "AdwBackButton":
                return True
            current = current.get_parent()
        return False

    def shell_controls(self, window):
        """The window's own controls: in no pane, and not libadwaita's back button."""
        panes = window_support.home_classes()
        return [
            widget
            for widget in census.controls(window)
            if census.home_of(widget, panes) is None and not self.is_libadwaita_back_button(widget)
        ]

    def test_every_shell_control_is_named_with_its_words(self):
        tmp = window_support.isolate(self, prefix="pn-reachability-shell-")
        window = window_support.build_window(self, tmp)
        counts = defaultdict(int)
        for widget in self.shell_controls(window):
            name = harness.accessible_name(widget)
            words = harness.shown_text(widget)
            with self.subTest(control=name or type(widget).__name__, words=words):
                self.assertTrue(name and name.strip(), "a shell control has no name")
                if words:
                    self.assertTrue(name.startswith(words), f"{name!r} does not begin with {words!r}")
            counts[name] += 1
        self.assertEqual(dict(counts), self.EXPECTED)


@unittest.skipUnless(window_support.GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class MenuItemsTests(unittest.TestCase):
    """The ``Menu`` button's menu: About and Quit, with their actions."""

    @classmethod
    def setUpClass(cls):
        cls.Gtk = window_support.require_display()

    def items(self, model):
        """``[(label, action)]`` of a ``Gio.MenuModel``, sections opened."""
        found = []
        for index in range(model.get_n_items()):
            section = model.get_item_link(index, "section")
            if section is not None:
                found.extend(self.items(section))
                continue
            label = model.get_item_attribute_value(index, "label", None)
            action = model.get_item_attribute_value(index, "action", None)
            found.append((label and label.get_string(), action and action.get_string()))
        return found

    def test_the_menu_holds_about_and_quit(self):
        tmp = window_support.isolate(self, prefix="pn-reachability-menu-")
        window = window_support.build_window(self, tmp)
        menu = harness.find(window, "button", "Menu")
        self.assertEqual(menu.get_tooltip_text(), "Main menu")
        self.assertEqual(
            self.items(menu.get_menu_model()), [("About", "app.about"), ("Quit", "app.quit")]
        )


if __name__ == "__main__":
    unittest.main()
