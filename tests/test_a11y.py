"""One helper names every control, and the name can be read back (issue #254).

Every control the app names for screen readers goes through
``studio.ui.a11y.set_accessible_label``. GTK cannot read an accessible
label back from Python, and CI runs with ``GTK_A11Y=none``, where a
widget has no accessibility context at all, so the helper also records
the name on the widget and ``accessible_label`` reads it back. The GUI
test harness (``tests/gui_harness.py``) finds controls by that name.

1. ``HelperCopyTests`` (no display, AST only): no private copy of the
   helper is left anywhere in ``studio/``, it is defined once, and
   nothing else sets the label property.
2. ``RecordedNameTests`` (skips without a display): a name survives the
   Python wrapper being dropped, also in a child process that runs with
   ``GTK_A11Y=none``.

Issue: https://github.com/NRC2021/densilume/issues/254

Run from the repo root:

    GTK_A11Y=none python3 -m unittest tests.test_a11y -v
"""

import ast
import gc
import importlib
import os
import subprocess
import sys
import textwrap
import unittest
from pathlib import Path
from types import SimpleNamespace

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

STUDIO = REPO_ROOT / "studio"
#: The one module allowed to define the helper and set the label property.
A11Y_MODULE = STUDIO / "ui" / "a11y.py"


def _gtk_available() -> bool:
    try:
        import gi

        gi.require_version("Gtk", "4.0")
        gi.require_version("Adw", "1")
        return True
    except Exception:
        return False


GTK_AVAILABLE = _gtk_available()


def _studio_trees():
    """(path relative to the repo, parsed module) for every file in studio/."""
    for path in sorted(STUDIO.rglob("*.py")):
        yield path.relative_to(REPO_ROOT), ast.parse(path.read_text(), str(path))


def _sets_label_property(call):
    """True when ``call`` is ``….update_property(…, [Gtk.AccessibleProperty.LABEL], …)``."""
    func = call.func
    if not (isinstance(func, ast.Attribute) and func.attr == "update_property"):
        return False
    return any(
        isinstance(node, ast.Attribute)
        and node.attr == "LABEL"
        and isinstance(node.value, ast.Attribute)
        and node.value.attr == "AccessibleProperty"
        for arg in call.args
        for node in ast.walk(arg)
    )


class HelperCopyTests(unittest.TestCase):
    """No copy of the naming helper is left (issue #254, acceptance box 4)."""

    def test_no_private_copy_or_alias_remains(self):
        """``_set_accessible_label`` is neither defined nor named anywhere."""
        found = []
        for rel, tree in _studio_trees():
            for node in ast.walk(tree):
                if isinstance(node, ast.FunctionDef) and node.name == "_set_accessible_label":
                    found.append(f"{rel}:{node.lineno} defines it")
                elif isinstance(node, ast.Name) and node.id == "_set_accessible_label":
                    found.append(f"{rel}:{node.lineno} uses it")
                elif isinstance(node, ast.Attribute) and node.attr == "_set_accessible_label":
                    found.append(f"{rel}:{node.lineno} uses it")
                elif isinstance(node, ast.alias) and "_set_accessible_label" in (
                    node.name,
                    node.asname,
                ):
                    found.append(f"{rel} imports it")
        self.assertEqual(found, [], "private copies of the naming helper remain")

    def test_the_helper_is_defined_once_in_the_a11y_module(self):
        """``set_accessible_label`` has exactly one definition: studio/ui/a11y.py."""
        definitions = [
            f"{rel}:{node.lineno}"
            for rel, tree in _studio_trees()
            for node in ast.walk(tree)
            if isinstance(node, ast.FunctionDef) and node.name == "set_accessible_label"
        ]
        self.assertEqual(definitions, ["studio/ui/a11y.py:%d" % self._definition_line()])

    def _definition_line(self):
        if not A11Y_MODULE.is_file():
            self.fail("studio/ui/a11y.py does not exist")
        tree = ast.parse(A11Y_MODULE.read_text())
        for node in tree.body:
            if isinstance(node, ast.FunctionDef) and node.name == "set_accessible_label":
                return node.lineno
        self.fail("studio/ui/a11y.py does not define set_accessible_label")

    def test_nothing_else_sets_the_label_property(self):
        """Only the helper calls ``update_property`` with ``AccessibleProperty.LABEL``.

        A second path would name a control without recording the name,
        so the harness could not find it.
        """
        others = [
            f"{rel}:{node.lineno}"
            for rel, tree in _studio_trees()
            if rel != A11Y_MODULE.relative_to(REPO_ROOT)
            for node in ast.walk(tree)
            if isinstance(node, ast.Call) and _sets_label_property(node)
        ]
        self.assertEqual(others, [], "the label property is set outside studio/ui/a11y.py")

    def test_every_caller_imports_the_shared_helper(self):
        """A module that calls the helper imports it from a11y (or the tools' re-export)."""
        allowed = {("a11y", 1), ("a11y", 2), ("_common", 1), ("tools._common", 1)}
        problems = []
        for rel, tree in _studio_trees():
            calls = [
                node
                for node in ast.walk(tree)
                if isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "set_accessible_label"
            ]
            if not calls or rel == A11Y_MODULE.relative_to(REPO_ROOT):
                continue
            sources = {
                (node.module, node.level)
                for node in ast.walk(tree)
                if isinstance(node, ast.ImportFrom)
                and any(alias.name == "set_accessible_label" for alias in node.names)
            }
            if not sources or not sources <= allowed:
                problems.append(f"{rel}: imports it from {sorted(sources) or 'nowhere'}")
        self.assertEqual(problems, [])


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class RecordedNameTests(unittest.TestCase):
    """Names can be read back under ``GTK_A11Y=none`` (acceptance box 2)."""

    @classmethod
    def setUpClass(cls):
        from gi.repository import Gtk

        if not Gtk.init_check():
            raise unittest.SkipTest("no display available for GUI tests")
        cls.Gtk = Gtk
        cls.a11y = importlib.import_module("studio.ui.a11y")

    def test_a_name_survives_the_python_wrapper_being_dropped(self):
        """Named, packed, unreferenced, collected: the name still reads back.

        A module-level ``weakref.WeakKeyDictionary`` fails this: PyGObject
        frees the wrapper, so a later lookup gets a new key.
        """
        box = self.Gtk.Box()
        button = self.Gtk.Button(label="Start Scan")
        self.a11y.set_accessible_label(button, "Start scan")
        box.append(button)
        del button
        gc.collect()

        fetched = box.get_first_child()
        self.assertIsInstance(fetched, self.Gtk.Button)
        self.assertEqual(self.a11y.accessible_label(fetched), "Start scan")

    def test_an_unnamed_widget_has_no_recorded_name(self):
        self.assertIsNone(self.a11y.accessible_label(self.Gtk.Button(label="Refresh")))

    def test_naming_again_replaces_the_name(self):
        button = self.Gtk.Button()
        self.a11y.set_accessible_label(button, "First")
        self.a11y.set_accessible_label(button, "Second")
        self.assertEqual(self.a11y.accessible_label(button), "Second")

    def test_the_name_is_recorded_even_when_gtk_refuses_it(self):
        """The record comes first: a failing ``update_property`` loses nothing."""
        refuses = SimpleNamespace()  # has no update_property at all
        self.a11y.set_accessible_label(refuses, "Batch name")
        self.assertEqual(self.a11y.accessible_label(refuses), "Batch name")

    def test_the_tools_use_the_same_helper(self):
        """``tools._common`` re-exports the helper; it is not a copy."""
        common = importlib.import_module("studio.ui.tools._common")
        self.assertIs(common.set_accessible_label, self.a11y.set_accessible_label)

    def test_names_read_back_in_a_child_process_under_gtk_a11y_none(self):
        """The same check in a fresh interpreter started with ``GTK_A11Y=none``."""
        script = textwrap.dedent(
            """
            import gc, os, sys
            sys.path.insert(0, os.getcwd())
            import gi
            gi.require_version("Gtk", "4.0")
            from gi.repository import Gtk
            if not Gtk.init_check():
                print("SKIP no display")
                sys.exit(0)
            from studio.ui.a11y import accessible_label, set_accessible_label
            box = Gtk.Box()
            button = Gtk.Button(label="Export Archive")
            set_accessible_label(button, "Export archive")
            box.append(button)
            del button
            gc.collect()
            print("NAME", os.environ.get("GTK_A11Y"), accessible_label(box.get_first_child()))
            """
        )
        env = dict(os.environ, GTK_A11Y="none")
        done = subprocess.run(
            [sys.executable, "-c", script],
            cwd=str(REPO_ROOT),
            env=env,
            capture_output=True,
            text=True,
            timeout=120,
        )
        if done.stdout.startswith("SKIP"):
            self.skipTest(done.stdout.strip())
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stdout.strip().splitlines()[-1], "NAME none Export archive")


if __name__ == "__main__":
    unittest.main()
