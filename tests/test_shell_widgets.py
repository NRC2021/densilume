"""The new main window's parts, each on its own (issue #257).

Built with no ``StudioWindow`` around them:

- ``WorkspaceSwitcherTests``: four named buttons in order, each with its
  "Switch to … (Ctrl+N)" tooltip; exactly one is active, in the header
  row and the bottom bar alike; picking one reports it.
- ``JobsDrawerTests``: the drawer opens, closes and toggles;
  ``is_child_shown`` and ``kit.is_out_of_view`` say its contents are
  hidden while it is closed; its pane sits in a two-way scroller; it is
  the place "Jobs"; it sits beside the workspace only from 1,500 px
  (Luz, 2027-01-01).
- ``StatusLightTests`` and ``StatusBarTests``: the light's name holds its
  words and its tooltip the detail; the bar shows the session's scanner
  and newest running job, ``Scanning…`` while the scanner is in use and
  ``No jobs running`` when nothing runs.
- ``LegacyWorkspaceTests``: a workspace with two views shows exactly
  one, switches with its named view buttons, puts each pane in a
  scroller that scrolls both ways (Luz, 2027-01-01), is the place named
  after it, and ``kit.is_out_of_view`` is true for a view not shown.
- ``RegistryTests`` (no display): the four workspaces, their views and
  the Jobs pane, in D1's order.

GUI tests skip without a display; no window is ever presented.

Issue: https://github.com/NRC2021/densilume/issues/257

Run from the repo root:

    GTK_A11Y=none python3 -m unittest tests.test_shell_widgets -v
"""

import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tests import gui_harness as harness  # noqa: E402
from tests import window_support  # noqa: E402

GTK_AVAILABLE = window_support.GTK_AVAILABLE

WORKSPACES = (
    ("capture", "Capture", "scanner-symbolic", "Ctrl+1"),
    ("library", "Library", "folder-pictures-symbolic", "Ctrl+2"),
    ("develop", "Develop", "document-edit-symbolic", "Ctrl+3"),
    ("export", "Export", "document-save-symbolic", "Ctrl+4"),
)


class RegistryTests(unittest.TestCase):
    """D1: which pane lives where (no display needed)."""

    def test_four_workspaces_in_order_with_their_views(self):
        from studio.ui.shell import registry

        self.assertEqual(
            [(spec.id, spec.title, spec.views) for spec in registry.WORKSPACES],
            [
                ("capture", "Capture", (("scan", "Scan"), ("calibration", "Calibration"))),
                ("library", "Library", (("library", "Browse"), ("compare", "Compare"))),
                ("develop", "Develop", (("edit", "Edit"), ("convert", "Convert"))),
                ("export", "Export", (("export", "Export"),)),
            ],
        )
        self.assertEqual(registry.JOBS_PANE, "queue")
        self.assertEqual(registry.home_of_pane("queue"), ("jobs", None))
        self.assertEqual(registry.home_of_pane("convert"), ("develop", "convert"))
        self.assertEqual(registry.START_WORKSPACE, "capture")
        panes = [view for spec in registry.WORKSPACES for view, _title in spec.views]
        self.assertEqual(
            sorted(panes + [registry.JOBS_PANE]),
            sorted(["scan", "library", "convert", "compare", "export", "queue", "calibration", "edit"]),
            "every one of today's eight panes has exactly one home",
        )


class _GuiCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.Gtk = window_support.require_display()

    def in_window(self, widget):
        """Put ``widget`` in a window that is destroyed when the test ends."""
        window = self.Gtk.Window()
        window.set_child(widget)
        self.addCleanup(window.destroy)
        return window


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class WorkspaceSwitcherTests(_GuiCase):
    def make(self):
        from studio.ui.shell.switcher import WorkspaceSwitcher

        picked = []
        switcher = WorkspaceSwitcher(WORKSPACES, on_selected=picked.append)
        box = self.Gtk.Box(orientation=self.Gtk.Orientation.VERTICAL)
        box.append(switcher.header)
        box.append(switcher.bottom)
        self.in_window(box)
        return switcher, picked

    def test_four_named_buttons_in_order_each_with_its_tooltip(self):
        switcher, _picked = self.make()
        buttons = harness.find_all(switcher.header, "toggle-button")
        self.assertEqual(
            [harness.accessible_name(button) for button in buttons],
            ["Capture", "Library", "Develop", "Export"],
        )
        for button, (_id, title, _icon, key) in zip(buttons, WORKSPACES):
            self.assertEqual(harness.shown_text(button), title)
            self.assertEqual(button.get_tooltip_text(), f"Switch to {title} ({key})")

    def test_exactly_one_is_active_in_both_rows(self):
        switcher, picked = self.make()
        for row in (switcher.header, switcher.bottom):
            active = [b for b in harness.find_all(row, "toggle-button") if b.get_active()]
            self.assertEqual([harness.accessible_name(b) for b in active], ["Capture"])

        harness.toggle(harness.find(switcher.header, "toggle-button", "Develop"), True)
        self.assertEqual(picked, ["develop"])
        self.assertEqual(switcher.get_active(), "develop")
        for row in (switcher.header, switcher.bottom):
            active = [b for b in harness.find_all(row, "toggle-button") if b.get_active()]
            self.assertEqual([harness.accessible_name(b) for b in active], ["Develop"])

        switcher.set_active("export")  # the window's own switch reports nothing
        self.assertEqual(picked, ["develop"])
        self.assertTrue(harness.find(switcher.bottom, "toggle-button", "Export").get_active())

    def test_a_click_on_the_active_button_reports_it_picked_again(self):
        """Grouped toggle buttons emit no "toggled" for the active one, so its click is caught."""
        switcher, picked = self.make()
        for row in (switcher.header, switcher.bottom):
            with self.subTest(row=row.get_css_classes()[-1]):
                del picked[:]
                capture = harness.find(row, "toggle-button", "Capture")
                harness.click(capture)
                self.assertEqual(picked, ["capture"])
                self.assertTrue(capture.get_active(), "the active button went off")
                self.assertEqual(switcher.get_active(), "capture")
        # A click on another button is reported once, as before.
        del picked[:]
        harness.click(harness.find(switcher.header, "toggle-button", "Library"))
        self.assertEqual(picked, ["library"])
        self.assertTrue(harness.find(switcher.bottom, "toggle-button", "Library").get_active())


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class JobsDrawerTests(_GuiCase):
    def make(self):
        from studio.ui.shell.jobs_drawer import JobsDrawer

        drawer = JobsDrawer()
        content = self.Gtk.Button(label="A workspace control")
        drawer.set_content(content)
        pane = self.Gtk.Box()
        inside = self.Gtk.Button(label="Run Queue")
        pane.append(inside)
        drawer.set_pane(pane)
        self.in_window(drawer)
        return drawer, content, pane, inside

    def test_it_opens_closes_and_toggles(self):
        drawer, _content, _pane, _inside = self.make()
        self.assertFalse(drawer.is_open())
        drawer.open()
        self.assertTrue(drawer.is_open())
        drawer.toggle()
        self.assertFalse(drawer.is_open())
        drawer.toggle()
        harness.click(harness.find(drawer, "button", "Close Jobs"))
        self.assertFalse(drawer.is_open())

    def test_its_contents_are_out_of_view_only_while_it_is_closed(self):
        from studio.ui import kit

        drawer, content, _pane, inside = self.make()
        self.assertFalse(drawer.is_child_shown(inside))
        self.assertTrue(kit.is_out_of_view(inside))
        self.assertFalse(harness.is_reachable(inside))
        self.assertFalse(kit.is_out_of_view(content), "the workspace is always in view")
        drawer.open()
        self.assertTrue(drawer.is_child_shown(inside))
        self.assertFalse(kit.is_out_of_view(inside))
        self.assertTrue(harness.is_reachable(inside))

    def test_it_is_jobs_and_its_pane_scrolls_both_ways(self):
        from studio.ui import kit

        drawer, _content, pane, inside = self.make()
        self.assertEqual(kit.place_name(inside), "Jobs")
        self.assertIs(drawer.get_pane(), pane)
        scroller = harness.owner(pane, self.Gtk.ScrolledWindow)
        self.assertEqual(
            scroller.get_policy(), (self.Gtk.PolicyType.AUTOMATIC, self.Gtk.PolicyType.AUTOMATIC)
        )
        close = harness.find(drawer, "button", "Close Jobs", reachable=None)
        self.assertEqual(close.get_tooltip_text(), "Close Jobs (Ctrl+J)")
        self.assertTrue(harness.find_all(drawer, "label", "Jobs", reachable=None))

    def test_it_sits_beside_the_workspace_only_from_1500_px(self):
        from studio.ui.shell import jobs_drawer

        self.assertEqual(jobs_drawer.BESIDE_FROM_WIDTH, 1500)
        drawer, _content, _pane, _inside = self.make()
        split = drawer.get_split_view()
        self.assertEqual(split.get_sidebar_position(), self.Gtk.PackType.END)
        self.assertLessEqual(split.get_max_sidebar_width(), 560)
        split.set_collapsed(True)  # what the window's breakpoint does below 1,500 px
        self.assertFalse(drawer.is_beside())

    def test_only_a_person_opens_or_closes_it_not_the_window_width(self):
        drawer, _content, _pane, _inside = self.make()
        split = drawer.get_split_view()
        split.set_collapsed(True)
        split.set_collapsed(False)  # the window widened past 1,500 px
        self.assertFalse(drawer.is_open(), "widening the window opened Jobs")
        drawer.open()
        split.set_collapsed(True)  # the window narrowed below 1,500 px
        self.assertTrue(drawer.is_open(), "narrowing the window closed Jobs")


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class StatusLightTests(_GuiCase):
    def test_the_name_holds_the_words_and_the_tooltip_the_detail(self):
        from studio.ui import kit

        light = kit.StatusLight("Scanner", kit.LIGHT_OK, "Epson Perfection V550 — Ready", "epkowa")
        self.in_window(light)
        self.assertEqual(harness.accessible_name(light.get_light()), "Scanner: Epson Perfection V550 — Ready")
        self.assertEqual(light.get_words(), "Epson Perfection V550 — Ready")
        self.assertEqual(light.get_tooltip_text(), "Epson Perfection V550 — Ready\nepkowa")
        self.assertIn("success", light.get_light().get_css_classes())
        light.set_status(kit.LIGHT_ERROR, "No scanner detected")
        self.assertEqual(harness.accessible_name(light.get_light()), "Scanner: No scanner detected")
        self.assertIn("error", light.get_light().get_css_classes())
        self.assertNotIn("success", light.get_light().get_css_classes())
        with self.assertRaises(ValueError):
            light.set_status(kit.LIGHT_OK, " ")
        with self.assertRaises(ValueError):
            light.set_status("green", "Ready")


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class StatusBarTests(_GuiCase):
    def test_it_shows_the_session_scanner_and_newest_running_job(self):
        from studio import session as session_module
        from studio.session import AppSession
        from studio.ui import kit
        from studio.ui.shell.status_bar import StatusBar

        bar = StatusBar()
        self.in_window(bar)
        session = AppSession()
        bar.follow(session)
        light = bar.get_scanner_light()
        self.assertEqual(light.get_words(), "Checking…")
        self.assertEqual(bar.get_jobs_text(), "No jobs running")

        session.set_scanner(kit.LIGHT_ERROR, "No scanner detected", "Plug it in and click Refresh")
        self.assertEqual(harness.accessible_name(light.get_light()), "Scanner: No scanner detected")
        self.assertIn("Plug it in", light.get_tooltip_text())

        session.report_activity("convert", session_module.KIND_WORK, "1 of 5 converters finished…", True)
        self.assertEqual(bar.get_jobs_text(), "1 of 5 converters finished…")
        session.report_activity("scan", session_module.KIND_SCANNER, "Scanning…", True)
        self.assertEqual(light.get_words(), "Scanning…")
        self.assertEqual(bar.get_jobs_text(), "Scanning…")
        session.report_activity("scan", session_module.KIND_SCANNER, "", False)
        self.assertEqual(light.get_words(), "No scanner detected")
        self.assertEqual(bar.get_jobs_text(), "1 of 5 converters finished…")
        session.report_activity("convert", session_module.KIND_WORK, "", False)
        self.assertEqual(bar.get_jobs_text(), "No jobs running")


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class LegacyWorkspaceTests(_GuiCase):
    def build(self, workspace_class, panes):
        """The widget ``workspace_class`` builds around ``panes``, in a window.

        The workspace is built through its ``build(ctx)`` seam, with
        stand-in panes instead of today's and a context that only
        records the actions it claims.
        """
        from studio.ui.shell.workspace import ShellContext

        class Hosted(workspace_class):
            def build_panes(self, ctx):
                return panes

        ctx = ShellContext(
            settings=None, session=None, status=None, jobs=None,
            show_toast=lambda message: None, show_workspace=lambda workspace_id: None,
            reveal=lambda widget: True, route_action=lambda name, handler: None,
        )
        widget = Hosted().build(ctx)
        self.in_window(widget)
        return widget

    def make(self):
        from studio.ui.shell.registry import LegacyCapture

        panes = {"scan": self.Gtk.Box(), "calibration": self.Gtk.Box()}
        controls = {}
        for view_id, pane in panes.items():
            controls[view_id] = self.Gtk.Button(label=f"{view_id} control")
            pane.append(controls[view_id])
        workspace = self.build(LegacyCapture, panes)
        return workspace, panes, controls

    def test_two_views_show_exactly_one_and_switch_with_named_buttons(self):
        workspace, panes, _controls = self.make()
        self.assertEqual(workspace.views(), [("scan", "Scan"), ("calibration", "Calibration")])
        self.assertEqual(workspace.visible_view(), "scan")
        self.assertEqual([harness.is_reachable(p) for p in panes.values()], [True, False])

        harness.toggle(harness.find(workspace, "toggle-button", "Calibration"), True)
        self.assertEqual(workspace.visible_view(), "calibration")
        self.assertEqual([harness.is_reachable(p) for p in panes.values()], [False, True])

        workspace.show_view("scan")
        self.assertTrue(harness.find(workspace, "toggle-button", "Scan").get_active())
        self.assertEqual(workspace.view_of(panes["calibration"]), "calibration")
        with self.assertRaises(KeyError):
            workspace.show_view("nowhere")

    def test_a_view_not_shown_is_out_of_view_and_each_pane_scrolls_both_ways(self):
        from studio.ui import kit

        workspace, panes, controls = self.make()
        self.assertFalse(kit.is_out_of_view(controls["scan"]))
        self.assertTrue(kit.is_out_of_view(controls["calibration"]))
        self.assertEqual(kit.place_name(controls["calibration"]), "Capture")
        for pane in panes.values():
            scroller = harness.owner(pane, self.Gtk.ScrolledWindow)
            self.assertIsNotNone(scroller)
            self.assertEqual(
                scroller.get_policy(),
                (self.Gtk.PolicyType.AUTOMATIC, self.Gtk.PolicyType.AUTOMATIC),
            )

    def test_one_view_has_no_view_buttons(self):
        from studio.ui.shell.registry import LegacyExport

        pane = self.Gtk.Box()
        workspace = self.build(LegacyExport, {"export": pane})
        self.assertEqual(harness.find_all(workspace, "toggle-button"), [])
        self.assertTrue(harness.is_reachable(pane))


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class PlaceNameTests(_GuiCase):
    def test_a_widget_outside_any_place_has_none(self):
        from studio.ui import kit

        button = self.Gtk.Button(label="Alone")
        self.in_window(button)
        self.assertIsNone(kit.place_name(button))


if __name__ == "__main__":
    unittest.main()
