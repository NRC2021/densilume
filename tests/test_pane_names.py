"""No text the app shows names a pane of the old sidebar (issue #257, D11).

#257 replaces the sidebar with four workspaces and the Jobs drawer, so
"the Scan pane" or "the Edit pane" no longer names a place a person can
find. D11 (ADR-0012) says any such string is reworded to name its new
home: "see Capture", "in Develop", "Library › Compare", "Jobs".

``PaneNameRatchetTests`` reads every string constant in ``studio/``
(docstrings excepted: they are for readers of the code) and fails on one
that names "the X pane" for a pane of the old sidebar, or the old
"see the {pane} pane" template. ``ALLOWED`` lists the strings still
allowed, with why; it may only shrink (#261–#268 empty it). A string it
lists that the app no longer has fails too, so the list never holds a
stale entry.

No display needed.

Issue: https://github.com/NRC2021/densilume/issues/257

Run from the repo root:

    python3 -m unittest tests.test_pane_names -v
"""

import ast
import re
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
STUDIO = REPO_ROOT / "studio"

#: The panes of the old sidebar, as the strings named them.
OLD_PANES = (
    "Scan", "Library", "Convert", "Compare", "Export", "Queue", "Calibration", "Edit",
)
PANE_NAME = re.compile(r"\b(?:%s) pane\b|\{pane\} pane" % "|".join(OLD_PANES))

#: Strings that may still name an old pane: (file, text) -> why. Only
#: shrinks.
ALLOWED = {}


def _docstring_nodes(tree):
    """The string constants that are docstrings (module, class, function)."""
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            body = node.body
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
                if isinstance(body[0].value.value, str):
                    found.add(id(body[0].value))
    return found


def _module_docstring_like(tree):
    """String statements that stand alone (``#:``-style notes written as strings)."""
    return {
        id(node.value)
        for node in ast.walk(tree)
        if isinstance(node, ast.Expr)
        and isinstance(node.value, ast.Constant)
        and isinstance(node.value.value, str)
    }


def pane_name_strings(root=STUDIO, base=REPO_ROOT):
    """Every (file, text) in ``root`` whose string constant names an old pane.

    ``file`` is relative to ``base``.
    """
    hits = []
    for path in sorted(root.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        skip = _docstring_nodes(tree) | _module_docstring_like(tree)
        parts = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.JoinedStr):
                # An f-string: judge its literal parts joined together.
                text = "".join(
                    value.value
                    for value in node.values
                    if isinstance(value, ast.Constant) and isinstance(value.value, str)
                )
                for value in node.values:
                    parts[id(value)] = True
                if PANE_NAME.search(text):
                    hits.append((path.relative_to(base).as_posix(), text))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Constant)
                and isinstance(node.value, str)
                and id(node) not in skip
                and id(node) not in parts
                and PANE_NAME.search(node.value)
            ):
                hits.append((path.relative_to(base).as_posix(), node.value))
    return hits


class PaneNameRatchetTests(unittest.TestCase):
    def test_no_string_names_a_pane_of_the_old_sidebar(self):
        problems = [
            f"{file}: {text!r} names a pane of the old sidebar; name its new home "
            "(a workspace, a view such as Library › Compare, or Jobs)"
            for file, text in pane_name_strings()
            if (file, text) not in ALLOWED
        ]
        self.assertEqual(problems, [], "\n".join(problems))

    def test_every_allowed_string_is_still_in_the_app(self):
        present = set(pane_name_strings())
        stale = [f"{file}: {text!r}" for file, text in ALLOWED if (file, text) not in present]
        self.assertEqual(stale, [], "drop these from ALLOWED: " + "; ".join(stale))

    def test_it_finds_a_pane_name_in_a_string_and_an_f_string_but_not_a_docstring(self):
        import os
        import tempfile

        scratch = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None
        with tempfile.TemporaryDirectory(prefix="pn-pane-names-", dir=scratch) as folder:
            sample = Path(folder) / "sample.py"
            sample.write_text(
                '"""The Scan pane, in a docstring."""\n'
                'A = "check the Scan pane"\n'
                'B = f"open {name} in the Edit pane"\n'
                'C = "{problem} — see the {pane} pane"\n'
                'D = "see Capture"\n'
                "def f():\n"
                '    """Queue pane docstring."""\n',
                encoding="utf-8",
            )
            found = pane_name_strings(Path(folder), base=Path(folder))
        texts = sorted(text for _file, text in found)
        self.assertEqual(
            texts,
            ["check the Scan pane", "open  in the Edit pane", "{problem} — see the {pane} pane"],
        )


if __name__ == "__main__":
    unittest.main()
