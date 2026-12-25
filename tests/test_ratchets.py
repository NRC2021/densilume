"""Two ratchets: test coupling and manual drift may only go down (issue #254).

1. ``PrivateReferenceRatchetTests`` counts the references the test files
   make to private names (a name that starts with ``_`` and is not a
   dunder; a mangled ``__x`` counts) and compares the count with the
   baseline in ``tests/ratchets/private_refs_baseline.json``. The count
   is an AST count over every ``tests/**/*.py`` file:

   A. every attribute access with a private name, such as
      ``window._stack``, except ``self._x`` or ``cls._x`` inside a class
      defined in that file that does not inherit from a name imported
      from ``studio``: that is the test's own state, fake or stub;
   B. a private string given as the second argument of ``getattr``,
      ``setattr``, ``hasattr``, ``delattr`` or ``patch.object``;
   C. a ``patch("a.b._c")`` target whose last part is private.

   A count above the baseline fails and names the files with the most
   references; a count below it also fails, asking for the baseline to
   be lowered, so the ratchet stays tight.

2. ``ManualLabelRatchetTests`` checks that every label the user manual
   quotes exists in the app's strings. A quote is a single-backtick span
   in ``docs/USER_MANUAL.md`` outside the code fences (whitespace
   collapsed). Paths, shell commands, keys, numbers and code are not UI
   text and are skipped. A label is found when it equals a string
   constant in ``studio/``, is a substring (3 characters or more) of
   one, matches an f-string or ``{name}`` template, or its own ``{…}``
   form equals one. The labels not found today are listed in
   ``tests/ratchets/manual_label_allowlist.json``, each with a reason
   (``composed`` at runtime, Pango ``markup`` in the code, or
   ``not-ui``). A new miss fails, and so does an allowlisted label that
   is now found or no longer quoted. The list shrinks to empty in #277.

Each ratchet also runs on small fixtures, to show that it fails when it
should. No display and no GTK are needed.

Issue: https://github.com/NRC2021/densilume/issues/254

Run from the repo root:

    python3 -m unittest tests.test_ratchets -v
"""

import ast
import json
import re
import sys
import textwrap
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

TESTS = REPO_ROOT / "tests"
STUDIO = REPO_ROOT / "studio"
MANUAL = REPO_ROOT / "docs" / "USER_MANUAL.md"
RATCHET_DATA = TESTS / "ratchets"
BASELINE_FILE = RATCHET_DATA / "private_refs_baseline.json"
ALLOWLIST_FILE = RATCHET_DATA / "manual_label_allowlist.json"
ALLOWLIST_REASONS = {"composed", "markup", "not-ui"}


# --- ratchet 1: private references in tests --------------------------------


def is_private(name):
    """A name that starts with "_" and is not a dunder (``__x`` counts)."""
    return name.startswith("_") and not (name.startswith("__") and name.endswith("__"))


def _root_name(expr):
    while isinstance(expr, ast.Attribute):
        expr = expr.value
    return expr.id if isinstance(expr, ast.Name) else None


def _names_imported_from_studio(tree):
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            if node.module.split(".")[0] == "studio":
                names.update(alias.asname or alias.name for alias in node.names)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.split(".")[0] == "studio":
                    names.add((alias.asname or alias.name).split(".")[0])
    return names


def _is_patch_object(func):
    """``patch.object`` or ``mock.patch.object``."""
    if not (isinstance(func, ast.Attribute) and func.attr == "object"):
        return False
    holder = func.value
    return (isinstance(holder, ast.Name) and holder.id == "patch") or (
        isinstance(holder, ast.Attribute) and holder.attr == "patch"
    )


def _is_patch(func):
    """``patch`` or ``mock.patch``."""
    return (isinstance(func, ast.Name) and func.id == "patch") or (
        isinstance(func, ast.Attribute) and func.attr == "patch"
    )


def _private_string(node):
    return isinstance(node, ast.Constant) and isinstance(node.value, str) and is_private(node.value)


def private_references(source, filename="<test>"):
    """Every private reference in ``source`` as (line, kind, name).

    ``kind`` is "attribute" (rule A), "string" (rule B) or "patch"
    (rule C).
    """
    tree = ast.parse(source, filename)
    from_studio = _names_imported_from_studio(tree)
    found = []

    def visit(node, in_own_class):
        for child in ast.iter_child_nodes(node):
            own = in_own_class
            if isinstance(child, ast.ClassDef):
                own = not any(_root_name(base) in from_studio for base in child.bases)
            if isinstance(child, ast.Attribute) and is_private(child.attr):
                own_state = (
                    own
                    and isinstance(child.value, ast.Name)
                    and child.value.id in ("self", "cls")
                )
                if not own_state:
                    found.append((child.lineno, "attribute", child.attr))
            elif isinstance(child, ast.Call):
                func, args = child.func, child.args
                reflective = (
                    isinstance(func, ast.Name)
                    and func.id in ("getattr", "setattr", "hasattr", "delattr")
                ) or _is_patch_object(func)
                if reflective and len(args) >= 2 and _private_string(args[1]):
                    found.append((child.lineno, "string", args[1].value))
                elif (
                    _is_patch(func)
                    and args
                    and isinstance(args[0], ast.Constant)
                    and isinstance(args[0].value, str)
                    and "." in args[0].value
                    and is_private(args[0].value.rsplit(".", 1)[1])
                ):
                    found.append((child.lineno, "patch", args[0].value))
            visit(child, own)

    visit(tree, False)
    return found


def count_by_file(root):
    """{path relative to ``root``: private reference count} for every test file."""
    counts = {}
    for path in sorted(root.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        hits = private_references(path.read_text(), str(path))
        if hits:
            counts[str(path.relative_to(root))] = len(hits)
    return counts


def check_private_references(counts, baseline):
    """None when the total equals ``baseline``, else the failure message."""
    total = sum(counts.values())
    if total == baseline:
        return None
    if total < baseline:
        return (
            f"Test files now make {total} private references, fewer than the "
            f"baseline of {baseline}. Good: lower the baseline to {total} in "
            f"{BASELINE_FILE.relative_to(REPO_ROOT)}."
        )
    worst = sorted(counts.items(), key=lambda item: (-item[1], item[0]))[:10]
    listed = ", ".join(f"{name} {count}" for name, count in worst)
    return (
        f"Test files now make {total} private references, {total - baseline} "
        f"more than the baseline of {baseline}. Find controls with "
        f"tests/gui_harness.py instead of a page's private attributes. "
        f"Files with the most: {listed}."
    )


def load_baseline():
    return json.loads(BASELINE_FILE.read_text())["private_references"]


class PrivateReferenceRatchetTests(unittest.TestCase):
    """Private references in the test files may only go down."""

    FIXTURE = textwrap.dedent(
        '''
        from unittest import mock
        from studio.ui.window import StudioWindow

        class Fake:
            def __init__(self):
                self._calls = []          # own state: not counted
                self.__hidden = 1         # own state: not counted

        class SubWindow(StudioWindow):
            def poke(self):
                return self._stack        # inherits from studio: counted

        class Case:
            def test(self, window):
                self._windows = []        # own state: not counted
                window._stack.get_visible_child_name()   # counted
                window.__mangled          # counted: mangled, not a dunder
                window.__class__          # dunder: not counted
                getattr(window, "_pages")                 # counted
                setattr(window, "public", 1)              # not counted
                mock.patch.object(window, "_on_scan")     # counted
                mock.patch("studio.ui.scan_page._notify") # counted
                mock.patch("studio.ui.window.Adw.MessageDialog")  # not counted

        def helper(page):
            return page._status_label     # counted
        '''
    )

    def test_the_fixture_gives_an_exact_count(self):
        found = private_references(self.FIXTURE)
        self.assertEqual(
            [(kind, name) for _line, kind, name in found],
            [
                ("attribute", "_stack"),
                ("attribute", "_stack"),
                ("attribute", "__mangled"),
                ("string", "_pages"),
                ("string", "_on_scan"),
                ("patch", "studio.ui.scan_page._notify"),
                ("attribute", "_status_label"),
            ],
        )

    def test_a_count_above_the_baseline_fails_naming_the_worst_files(self):
        message = check_private_references({"test_a.py": 5, "test_b.py": 3}, baseline=7)
        self.assertIsNotNone(message)
        self.assertIn("8 private references, 1 more than the baseline of 7", message)
        self.assertIn("test_a.py 5, test_b.py 3", message)

    def test_one_more_private_reference_in_a_test_file_fails(self):
        """Adding a single private reference to a fixture file trips the ratchet."""
        before = {"test_fixture.py": len(private_references(self.FIXTURE))}
        self.assertIsNone(check_private_references(before, baseline=7))
        after_source = self.FIXTURE + "\nwindow._pages['scan']\n"
        after = {"test_fixture.py": len(private_references(after_source))}
        self.assertIsNotNone(check_private_references(after, baseline=7))

    def test_a_count_below_the_baseline_asks_for_a_lower_baseline(self):
        message = check_private_references({"test_a.py": 4}, baseline=7)
        self.assertIsNotNone(message)
        self.assertIn("lower the baseline to 4", message)
        self.assertIsNone(check_private_references({"test_a.py": 7}, baseline=7))

    def test_the_test_files_match_the_baseline(self):
        message = check_private_references(count_by_file(TESTS), load_baseline())
        if message:
            self.fail(message)


# --- ratchet 2: labels the manual quotes ------------------------------------


def manual_quotes(text):
    """[(line, quoted text)] for every single-backtick span outside fences."""
    quotes = []
    chunks, current, fenced = [], [], False
    for number, line in enumerate(text.splitlines(), 1):
        if line.lstrip().startswith("```"):
            fenced = not fenced
            chunks.append(current)
            current = []
            continue
        if not fenced:
            current.append((number, line))
    chunks.append(current)
    for chunk in chunks:
        if not chunk:
            continue
        joined = "\n".join(line for _number, line in chunk)
        starts, offset = [], 0
        for number, line in chunk:
            starts.append((offset, number))
            offset += len(line) + 1
        for match in re.finditer(r"(?<!`)`([^`]+)`(?!`)", joined):
            line = max(number for start, number in starts if start <= match.start())
            quotes.append((line, re.sub(r"\s+", " ", match.group(1)).strip()))
    return quotes


_SHELL_STARTS = (
    "python3", "./", "scanimage", "xvfb-run", "gh ", "git ", "ruff", "pip", "sudo",
    "timeout ", "~/.venvs", "darktable-cli", "minilab ", "snap ", "export ", "GTK_", "cd ",
)
_EXTENSION = re.compile(
    r"\.(py|md|json|tiff?|xmp|jpe?g|sh|desktop|db|ic[cm]|txt|csv|png|pdf|log|css|zip"
    r"|tar|gz|cube)\b",
    re.I,
)
_KEY = re.compile(
    r"^((Ctrl|Shift|Alt|Super)\+\S+(\s*/\s*(Ctrl|Shift|Alt|Super)\+\S+)*|F\d{1,2}|Escape"
    r"|Esc|Enter|Return|Tab|Space|Delete|Backspace|Page ?(Up|Down)|Home|End)$"
)


def quote_kind(text):
    """"label" for UI text; otherwise path, shell, key, number or code."""
    if text.startswith(("~", "/", "./")) or ("/" in text and " " not in text):
        return "path"
    if _EXTENSION.search(text) and " " not in text:
        return "path"
    if text.startswith(_SHELL_STARTS):
        return "shell"
    if _KEY.match(text):
        return "key"
    if re.fullmatch(r"[\d.,%×x ]+(dpi|px|mm|s|ms|bit|%)?", text):
        return "number"
    if " " not in text and (
        re.search(r"[_={}\[\]<>]", text)
        or text.startswith("-")
        or (text.islower() and re.search(r"[\d.]", text))
    ):
        return "code"
    return "label"


_PLACEHOLDER = "(?:.{1,40}?)"
_FORMAT_FIELD = re.compile(r"\{[a-z_0-9]*(?:[:!][^}]*)?\}")


class AppStrings:
    """The string constants and templates in a source tree's ``studio/``."""

    def __init__(self, sources):
        self.literals = set()
        self.templates = []  # (regex, length of the literal text)
        for source in sources:
            self._add(ast.parse(source))
        for literal in list(self.literals):
            if _FORMAT_FIELD.search(literal):
                parts = _FORMAT_FIELD.split(literal)
                self.templates.append(
                    (_PLACEHOLDER.join(re.escape(part) for part in parts), len("".join(parts).strip()))
                )
        self.normalised = {self._normalise(literal) for literal in self.literals}
        self.joined = "\0".join(sorted(self.literals))

    @classmethod
    def from_tree(cls, root):
        return cls(path.read_text() for path in sorted(root.rglob("*.py")))

    @staticmethod
    def _normalise(text):
        return re.sub(r"\{[^}]*\}", "{}", text)

    def _add(self, tree):
        def fold(node):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                return node.value
            if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
                left, right = fold(node.left), fold(node.right)
                if left is not None and right is not None:
                    return left + right
            return None

        for node in ast.walk(tree):
            if isinstance(node, ast.BinOp):
                folded = fold(node)
                if folded is not None:
                    self.literals.add(folded)
            elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                self.literals.add(node.value)
            elif isinstance(node, ast.JoinedStr):
                pattern, literal = [], []
                for part in node.values:
                    if isinstance(part, ast.Constant):
                        pattern.append(re.escape(part.value))
                        literal.append(part.value)
                    else:
                        pattern.append(_PLACEHOLDER)
                self.templates.append(("".join(pattern), len("".join(literal).strip())))

    def has(self, label):
        """True when the app shows ``label``, as written or as a template."""
        if label in self.literals:
            return True
        if "{" in label and self._normalise(label) in self.normalised:
            return True
        if len(label) >= 3 and label in self.joined:
            return True
        # A template only counts when its own text is a real part of the
        # label: otherwise f"{x}" would match everything.
        return any(
            length >= 4 and length * 3 >= len(label) and re.fullmatch(pattern, label, re.S)
            for pattern, length in self.templates
        )


def manual_label_misses(manual_text, app):
    """{label: first line} for each label the manual quotes that the app lacks."""
    misses = {}
    for line, text in manual_quotes(manual_text):
        if quote_kind(text) == "label" and not app.has(text):
            misses.setdefault(text, line)
    return misses


def check_manual_labels(manual_text, app, allowlist):
    """[failure lines]; empty when every quoted label exists or is allowlisted.

    ``allowlist`` maps a label to its reason. A label the app lacks and
    the list does not hold fails; so does a listed label that is now
    found or no longer quoted.
    """
    misses = manual_label_misses(manual_text, app)
    quoted = {text for _line, text in manual_quotes(manual_text)}
    problems = []
    for label, line in sorted(misses.items(), key=lambda item: item[1]):
        if label not in allowlist:
            problems.append(
                f"docs/USER_MANUAL.md line {line} quotes `{label}`, which is not in the app's "
                f"strings: fix the quote, or the label in the code"
            )
    for label in sorted(allowlist):
        if label not in quoted:
            problems.append(f"allowlisted `{label}` is no longer quoted: remove it from the allowlist")
        elif label not in misses:
            problems.append(f"allowlisted `{label}` is now found in the app: remove it from the allowlist")
    return problems


def load_allowlist():
    entries = json.loads(ALLOWLIST_FILE.read_text())["labels"]
    return {entry["label"]: entry["reason"] for entry in entries}


class ManualLabelRatchetTests(unittest.TestCase):
    """Every label the manual quotes exists in the app (or is allowlisted)."""

    APP = AppStrings(
        [
            textwrap.dedent(
                '''
                button = Gtk.Button(label="Start Scan")
                status = f"Converted {count} of {total} frames"
                LONG = "Scan Settings" + " for this exposure"
                TEMPLATE = "Saved preset {name}"
                '''
            )
        ]
    )

    MANUAL = textwrap.dedent(
        """
        Press `Start Scan`, then read `Converted 3 of 5 frames`.
        The section `Scan Settings for this exposure` and `Saved preset "Band"`
        show `Settings`. Paths such as `~/Pictures/scan.tiff`, keys such as
        `Ctrl+S` and code such as `jpeg_quality` are skipped.

        ```
        `Not checked inside a fence`
        ```
        """
    )

    def test_found_labels_pass(self):
        self.assertEqual(check_manual_labels(self.MANUAL, self.APP, {}), [])

    def test_a_quoted_label_missing_from_the_app_fails(self):
        manual = self.MANUAL + "\nClick `Run Everything`.\n"
        problems = check_manual_labels(manual, self.APP, {})
        self.assertEqual(len(problems), 1)
        self.assertIn("quotes `Run Everything`", problems[0])

    def test_an_allowlisted_miss_passes(self):
        manual = self.MANUAL + "\nClick `Run Everything`.\n"
        self.assertEqual(check_manual_labels(manual, self.APP, {"Run Everything": "composed"}), [])

    def test_a_stale_allowlist_entry_fails(self):
        found = check_manual_labels(self.MANUAL, self.APP, {"Start Scan": "composed"})
        self.assertEqual(len(found), 1)
        self.assertIn("`Start Scan` is now found", found[0])
        gone = check_manual_labels(self.MANUAL, self.APP, {"Run Everything": "composed"})
        self.assertEqual(len(gone), 1)
        self.assertIn("`Run Everything` is no longer quoted", gone[0])

    def test_a_wrapped_quote_is_one_label(self):
        manual = "Click `Start\n   Scan` now.\n"
        self.assertEqual(manual_quotes(manual), [(1, "Start Scan")])

    def test_what_is_not_ui_text_is_skipped(self):
        for text, kind in (
            ("~/Pictures", "path"),
            ("studio/ui/window.py", "path"),
            ("settings.json", "path"),
            ("python3 -m studio", "shell"),
            ("Ctrl+Shift+Z", "key"),
            ("F1", "key"),
            ("1600 dpi", "number"),
            ("jpeg_quality", "code"),
            ("--preview=yes", "code"),
            ("Start Scan", "label"),
        ):
            with self.subTest(text=text):
                self.assertEqual(quote_kind(text), kind)

    def test_every_allowlist_entry_has_a_reason(self):
        entries = json.loads(ALLOWLIST_FILE.read_text())["labels"]
        labels = [entry["label"] for entry in entries]
        self.assertEqual(len(labels), len(set(labels)), "an allowlisted label is listed twice")
        for entry in entries:
            with self.subTest(label=entry["label"]):
                self.assertIn(entry["reason"], ALLOWLIST_REASONS)

    def test_the_manual_quotes_only_labels_the_app_has(self):
        problems = check_manual_labels(
            MANUAL.read_text(), AppStrings.from_tree(STUDIO), load_allowlist()
        )
        if problems:
            self.fail("\n".join(problems))


if __name__ == "__main__":
    unittest.main()
