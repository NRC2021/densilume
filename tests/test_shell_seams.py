"""The joins later workspace issues build on (issue #257; the plan's Joins §1, §2 and §8).

#261, #264, #265 and #268 each replace one entry of
``studio.ui.shell.registry.WORKSPACES`` with a real workspace class, and
nothing else in the shell changes. These tests hold the shell to that:

- ``RegistryTests`` (no display): ``WORKSPACES`` is an ordered tuple of
  ``Workspace`` classes, four ``LegacyWorkspace`` entries, and importing
  the registry loads no GTK.
- ``ShellContextTests`` (no display): the context a workspace is built
  with has exactly the plan's parts.
- ``LegacyStartupTests`` (no display): ``LegacyWorkspace.apply_startup``
  hands each startup answer to its panes once, as the window did.
- ``ReplacedEntryTests``: a stand-in workspace takes the Export entry.
  The window builds it through ``build(ctx)`` with its own settings,
  session, status bar and Jobs drawer, shows it, calls ``shown()`` and
  ``hidden()``, hands it every startup answer, and routes the actions it
  claims: Ctrl+E switches to it first; Ctrl+Z reaches it only while it
  is on screen; Ctrl+Shift+Z, which it did not claim, does nothing there.
- ``LegacyClaimsTests``: in the real window, each shared action reaches
  the workspace that hosts its pane from every other workspace, and the
  startup answers land in ``session.capabilities`` and
  ``session.scanner``.

GUI tests skip without a display; no window is ever presented, and the
scanner, the converters and the real settings are never touched
(``tests/window_support.py``).

Issue: https://github.com/NRC2021/densilume/issues/257

Run from the repo root:

    GTK_A11Y=none python3 -m unittest tests.test_shell_seams -v
"""

import subprocess
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tests import file_dialog_support  # noqa: E402
from tests import gui_harness as harness  # noqa: E402
from tests import window_support  # noqa: E402

GTK_AVAILABLE = window_support.GTK_AVAILABLE

READY_SCANNER = SimpleNamespace(
    device_name="epkowa:interpreter:001:041", model="Epson Perfection V550 Photo"
)
READY_WORDS = "Epson Perfection V550 — Ready"

#: Every startup check's id, as ``studio.startup`` names them.
CHECK_IDS = {"scanner", "converters", "output-depths", "noise-reduction", "local-contrast"}


class RegistryTests(unittest.TestCase):
    """Joins §1: the registry lists workspace classes (no display needed)."""

    def test_the_registry_is_a_tuple_of_workspace_classes(self):
        from studio.ui.shell import registry
        from studio.ui.shell.workspace import LegacyWorkspace, Workspace

        self.assertIsInstance(registry.WORKSPACES, tuple)
        for workspace_class in registry.WORKSPACES:
            with self.subTest(workspace=workspace_class.__name__):
                self.assertIsInstance(workspace_class, type, "an entry is a class, not an instance")
                self.assertTrue(issubclass(workspace_class, Workspace))
                self.assertTrue(issubclass(workspace_class, LegacyWorkspace), "#257 hosts today's panes")
                self.assertEqual(workspace_class.place_name, workspace_class.title)
                self.assertTrue(workspace_class.icon_name.endswith("-symbolic"))
        self.assertEqual(
            [cls.id for cls in registry.WORKSPACES], ["capture", "library", "develop", "export"]
        )
        self.assertIs(registry.workspace("develop"), registry.WORKSPACES[2])

    def test_the_registry_and_the_workspace_base_load_no_gtk(self):
        code = (
            "import sys; sys.path.insert(0, sys.argv[1]); "
            "import studio.ui.shell.registry, studio.ui.shell.workspace, studio.ui.shell.shortcuts; "
            "print(sorted(name for name in sys.modules if name == 'gi' or name.startswith('gi.')))"
        )
        done = subprocess.run(
            [sys.executable, "-c", code, str(REPO_ROOT)],
            capture_output=True, text=True, timeout=60, check=True,
        )
        self.assertEqual(done.stdout.strip(), "[]", "importing the registry loaded GTK")

    def test_the_workspace_base_does_nothing_it_was_not_asked_to(self):
        from studio.ui.shell.workspace import Workspace

        class Bare(Workspace):
            id = "bare"
            title = "Bare"
            icon_name = "bare-symbolic"

        bare = Bare()
        self.assertEqual(Bare.place_name, "Bare", "the place name defaults to the title")
        self.assertIsNone(bare.shown())
        self.assertIsNone(bare.hidden())
        self.assertIsNone(bare.apply_startup({}))
        with self.assertRaises(NotImplementedError):
            bare.build(None)


class ShellContextTests(unittest.TestCase):
    """Joins §1: what ``build(ctx)`` gets (no display needed)."""

    def test_the_context_has_exactly_the_plan_s_parts(self):
        import dataclasses

        from studio.ui.shell.workspace import ShellContext

        self.assertEqual(
            [field.name for field in dataclasses.fields(ShellContext)],
            [
                "settings", "session", "status", "jobs",
                "show_toast", "show_workspace", "reveal", "route_action",
            ],
        )


class _Pane:
    """A stand-in pane that records the startup answers it is handed."""

    def __init__(self):
        self.calls = []

    def __getattr__(self, name):
        if not name.startswith("apply_"):
            raise AttributeError(name)
        return lambda *args: self.calls.append((name, *args))


class LegacyStartupTests(unittest.TestCase):
    """Joins §8: each ``LegacyWorkspace`` forwards the startup answers to its panes."""

    def event(self, check_id, kind, result=None, text="words"):
        from studio import startup

        return startup.StartupEvent(check_id=check_id, kind=kind, text=text, result=result)

    def test_each_answer_reaches_the_panes_that_need_it_once(self):
        from studio.ui.shell import registry

        capture = registry.LegacyCapture()
        capture.panes = {"scan": _Pane(), "calibration": _Pane()}
        scanner = self.event("scanner", "finished", result="probe answer")
        capabilities = {"scanner": scanner}
        capture.apply_startup(capabilities)
        depths = self.event("output-depths", "finished", result=("8", "16-gray"))
        capabilities = {**capabilities, "output-depths": depths}
        capture.apply_startup(capabilities)
        capture.apply_startup(capabilities)  # nothing new: nothing forwarded
        self.assertEqual(
            capture.panes["scan"].calls,
            [("apply_scanner_result", "probe answer"), ("apply_output_depths", ("8", "16-gray"))],
        )
        self.assertEqual(capture.panes["calibration"].calls, [])

    def test_a_failed_check_leaves_no_answer(self):
        from studio.ui.shell import registry

        capture = registry.LegacyCapture()
        capture.panes = {"scan": _Pane()}
        develop = registry.LegacyDevelop()
        develop.panes = {"edit": _Pane(), "convert": _Pane()}
        capabilities = {
            "scanner": self.event("scanner", "failed", text="no answer after 45 s"),
            "output-depths": self.event("output-depths", "failed"),
            "converters": self.event("converters", "failed"),
            "local-contrast": self.event("local-contrast", "failed"),
            "noise-reduction": self.event("noise-reduction", "failed"),
        }
        capture.apply_startup(capabilities)
        develop.apply_startup(capabilities)
        self.assertEqual(
            capture.panes["scan"].calls, [("apply_scanner_check_failure", "no answer after 45 s")]
        )
        self.assertEqual(develop.panes["convert"].calls, [("apply_adapter_availability", {})])
        self.assertEqual(develop.panes["edit"].calls, [("apply_local_contrast_check", False)])


class _WindowCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.Gtk = window_support.require_display()

    def setUp(self):
        self.tmp = window_support.isolate(self, prefix="pn-shell-seams-")


def stand_in_export():
    """A workspace class for the Export entry that records what the shell does with it."""
    from studio.ui.shell.workspace import Workspace

    class StandInExport(Workspace):
        id = "export"
        title = "Export"
        icon_name = "document-save-symbolic"
        instances = []
        #: Set by the test once the window exists.
        window = None

        def __init__(self):
            self.calls = []
            self.answers = []
            self.ctx = None
            self.widget = None
            StandInExport.instances.append(self)

        def build(self, ctx):
            from gi.repository import Gtk

            self.ctx = ctx
            self.widget = Gtk.Box()
            self.widget.append(Gtk.Button(label="Stand-in control"))
            ctx.route_action("export", self.on_export)
            ctx.route_action("undo", lambda: self.calls.append("undo"))
            return self.widget

        def on_export(self):
            self.calls.append(("export", StandInExport.window.visible_workspace()))

        def shown(self):
            self.calls.append("shown")

        def hidden(self):
            self.calls.append("hidden")

        def apply_startup(self, capabilities):
            self.answers.append(dict(capabilities))

    return StandInExport


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class ReplacedEntryTests(_WindowCase):
    """Joins §1, §2 and §8: a later issue replaces one entry, and the shell is unchanged."""

    def setUp(self):
        super().setUp()
        from studio.ui.shell import registry

        self.StandIn = stand_in_export()
        patcher = mock.patch.object(
            registry, "WORKSPACES", registry.WORKSPACES[:3] + (self.StandIn,)
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        self.window = window_support.build_window(self, self.tmp)
        self.StandIn.window = self.window
        self.assertEqual(len(self.StandIn.instances), 1, "the window made one instance")
        self.stand_in = self.StandIn.instances[0]

    def test_the_window_builds_it_with_the_shell_s_parts_and_shows_its_widget(self):
        from studio.ui.shell.jobs_drawer import JobsDrawer
        from studio.ui.shell.status_bar import StatusBar

        window, ctx = self.window, self.stand_in.ctx
        self.assertIs(ctx.settings, window.settings)
        self.assertIs(ctx.session, window.session)
        self.assertIs(ctx.status, harness.find_instance(window, StatusBar))
        self.assertIs(ctx.jobs, harness.find_instance(window, JobsDrawer))
        self.assertIs(window.get_workspace("export"), self.stand_in.widget)

        self.assertEqual(self.stand_in.calls, [], "built, but never shown yet")
        window.activate_action("win.workspace-4", None)
        harness.wait_idle()
        self.assertEqual(window.visible_workspace(), "export")
        self.assertTrue(harness.is_reachable(harness.find(window, "button", "Stand-in control")))
        self.assertTrue(harness.find(window, "toggle-button", "Export").get_active())
        window.activate_action("win.workspace-1", None)
        self.assertEqual(self.stand_in.calls, ["shown", "hidden"])

    def test_the_context_switches_reveals_and_toasts(self):
        from studio.ui.convert_page import ConvertPage

        window, ctx = self.window, self.stand_in.ctx
        ctx.show_workspace("library")
        self.assertEqual(window.visible_workspace(), "library")
        convert = harness.find_instance(window, ConvertPage)
        self.assertTrue(ctx.reveal(convert))
        harness.wait_idle()
        self.assertEqual(window.visible_workspace(), "develop")
        self.assertTrue(harness.is_reachable(convert))
        ctx.show_toast("A stand-in toast")
        harness.wait_idle()
        self.assertTrue(harness.shows_text(window, "A stand-in toast"))

    def test_an_action_it_claims_switches_to_it_first(self):
        self.assertEqual(self.window.visible_workspace(), "capture")
        self.window.activate_action("win.export", None)
        self.assertEqual(self.stand_in.calls, ["shown", ("export", "export")])
        self.assertEqual(self.window.visible_workspace(), "export")

    def test_undo_and_redo_go_only_to_the_workspace_on_screen(self):
        from studio.ui.edit_page import EditPage

        window = self.window
        edit = harness.find_instance(window, EditPage)
        with mock.patch.object(edit, "undo") as undo, mock.patch.object(edit, "redo") as redo:
            window.activate_action("win.workspace-4", None)
            window.activate_action("win.undo", None)
            window.activate_action("win.redo", None)  # not claimed here: nothing happens
            self.assertEqual(self.stand_in.calls, ["shown", "undo"])
            window.activate_action("win.workspace-1", None)  # Capture claims neither
            window.activate_action("win.undo", None)
            window.activate_action("win.redo", None)
            self.assertEqual(self.stand_in.calls, ["shown", "undo", "hidden"])
            self.assertEqual((undo.call_count, redo.call_count), (0, 0))
            window_support.show_home(window, EditPage)  # Develop claims both
            window.activate_action("win.undo", None)
            window.activate_action("win.redo", None)
            self.assertEqual((undo.call_count, redo.call_count), (1, 1))
        self.assertEqual(self.stand_in.calls, ["shown", "undo", "hidden"])

    def test_a_claim_is_checked(self):
        ctx = self.stand_in.ctx
        with self.assertRaisesRegex(ValueError, "not a shared action"):
            ctx.route_action("cancel", lambda: None)
        with self.assertRaisesRegex(ValueError, "already claimed by 'capture'"):
            ctx.route_action("scan", lambda: None)
        ctx.route_action("redo", lambda: None)  # undo and redo may have several owners

    def test_it_gets_every_startup_answer(self):
        from studio import startup

        answers = self.stand_in.answers
        self.assertEqual(len(answers), len(CHECK_IDS), "one call per check")
        self.assertEqual(set(answers[-1]), CHECK_IDS)
        self.assertEqual(answers[-1], self.window.session.capabilities)
        for check_id, answer in answers[-1].items():
            self.assertIsInstance(answer, startup.StartupEvent)
            self.assertEqual(answer.check_id, check_id)


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class LegacyClaimsTests(_WindowCase):
    """Joins §2 and §8 in the real window: the four ``LegacyWorkspace`` entries."""

    def test_each_shared_action_reaches_the_workspace_that_hosts_its_pane(self):
        from studio.ui.edit_page import EditPage
        from studio.ui.export_page import ExportPage
        from studio.ui.scan_page import ScanPage

        window = window_support.build_window(self, self.tmp)
        toasts = harness.collect_toasts(window)
        cases = (
            # (action, start from, lands on, its pane, what it says with nothing ready)
            ("scan", "library", "capture", ScanPage, "The scanner isn't ready yet — check Capture"),
            ("preview", "develop", "capture", ScanPage, "Preview needs a ready scanner — check Capture"),
            ("export", "capture", "export", ExportPage, "Nothing to export yet — convert a scan first"),
        )
        ids = ["capture", "library", "develop", "export"]
        for action, start, owner, pane, toast in cases:
            with self.subTest(action=action):
                window.activate_action(f"win.workspace-{ids.index(start) + 1}", None)
                del toasts[:]
                window.activate_action(f"win.{action}", None)
                harness.wait_idle()
                self.assertEqual(window.visible_workspace(), owner)
                self.assertTrue(harness.is_reachable(harness.find_instance(window, pane)))
                self.assertEqual(toasts, [toast], f"{action} never reached its pane")

        window.activate_action("win.workspace-4", None)
        with file_dialog_support.fake_file_dialogs() as dialogs:
            window.activate_action("win.open-file", None)
        self.assertEqual(len(dialogs), 1)
        self.assertEqual(dialogs.last.title, "Open Files…")
        self.assertEqual(window.visible_workspace(), "develop")
        self.assertTrue(harness.is_reachable(harness.find_instance(window, EditPage)))

    def test_startup_answers_land_in_the_session(self):
        from studio import startup

        window = window_support.build_window(self, self.tmp, scanners=[READY_SCANNER])
        capabilities = window.session.capabilities
        self.assertEqual(set(capabilities), CHECK_IDS)
        for check_id, answer in capabilities.items():
            with self.subTest(check=check_id):
                self.assertEqual(answer.kind, startup.EVENT_FINISHED)
        self.assertEqual(capabilities["scanner"].result.get_state(), startup.SCANNER_READY)
        # The Scan pane's own words (River R8), written as the answer reached it.
        self.assertEqual(window.session.scanner.words, READY_WORDS)


if __name__ == "__main__":
    unittest.main()
