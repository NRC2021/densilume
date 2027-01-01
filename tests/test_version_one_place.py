"""Issue #388 — the app version is typed in one place, ``studio/version.py``.

The About window and the desktop entry written by ``install.sh`` must show
that version, and no other file in ``studio/`` or ``install.sh`` may type it.

Issue: https://github.com/NRC2021/densilume/issues/388

Run from the repo root:

    python3 -m unittest tests.test_version_one_place -v
"""

import functools
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

_GTK_PROBE = (
    "import gi; gi.require_version('Gtk','4.0'); gi.require_version('Adw','1'); "
    "from gi.repository import Gtk, Adw"
)


def _gtk_available():
    probe = subprocess.run(
        [sys.executable, "-c", _GTK_PROBE], capture_output=True, timeout=60
    )
    return probe.returncode == 0


GTK_AVAILABLE = _gtk_available()
INSTALLER_CAN_RUN = GTK_AVAILABLE and shutil.which("bash") is not None


def _version():
    from studio import version
    return version.VERSION


class VersionModuleTests(unittest.TestCase):
    def test_version_is_a_dotted_number(self):
        self.assertRegex(_version(), r"^\d+\.\d+\.\d+$")

    def test_version_module_imports_no_gtk(self):
        code = (
            "import sys; import studio.version; "
            "sys.exit(1 if 'gi' in sys.modules else 0)"
        )
        result = subprocess.run(
            [sys.executable, "-c", code], cwd=str(REPO_ROOT), capture_output=True
        )
        self.assertEqual(result.returncode, 0, result.stderr)


@functools.lru_cache(maxsize=None)
def _started_app():
    """A started ``StudioApp`` whose ``app.about`` action can be activated.

    Without an application id it owns no bus name, so it can never hand the
    action to a running copy of the app. ``register`` runs its startup, which
    adds the actions. GTK exports every registered application at the same
    object path and nothing unexports it, so the test process starts one
    and shares it.
    """
    from studio import main

    app = main.StudioApp()
    app.set_application_id(None)
    app.register(None)
    return app


@unittest.skipUnless(GTK_AVAILABLE, "needs GTK 4 and libadwaita")
class AboutWindowVersionTests(unittest.TestCase):
    def test_about_window_shows_the_version_from_the_one_place(self):
        from studio import main

        app = _started_app()
        with mock.patch.object(main.Adw, "AboutWindow") as about:
            app.activate_action("about", None)
        about.assert_called_once()
        self.assertEqual(about.call_args.kwargs["version"], _version())

    def test_about_window_shows_a_changed_version(self):
        from studio import main

        app = _started_app()
        with mock.patch.object(main, "VERSION", "9.8.7"), \
                mock.patch.object(main.Adw, "AboutWindow") as about:
            app.activate_action("about", None)
        self.assertEqual(about.call_args.kwargs["version"], "9.8.7")


@unittest.skipUnless(INSTALLER_CAN_RUN, "install.sh needs bash, GTK 4 and libadwaita")
class InstallerVersionTests(unittest.TestCase):
    def setUp(self):
        parent = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None
        self.home = Path(tempfile.mkdtemp(prefix="densilume-home-", dir=parent))
        self.addCleanup(shutil.rmtree, self.home, ignore_errors=True)
        self.env = dict(os.environ)
        self.env.update({
            "HOME": str(self.home),
            "XDG_DATA_HOME": str(self.home / ".local" / "share"),
            "XDG_CONFIG_HOME": str(self.home / ".config"),
            "XDG_CACHE_HOME": str(self.home / ".cache"),
            "XDG_STATE_HOME": str(self.home / ".local" / "state"),
        })

    def test_desktop_entry_has_the_same_version(self):
        result = subprocess.run(
            ["bash", str(REPO_ROOT / "install.sh")],
            env=self.env, cwd=str(self.home),
            capture_output=True, text=True, timeout=300,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        entry = self.home / ".local" / "share" / "applications" / "io.github.nrc2021.Lumenosity.desktop"
        self.assertTrue(entry.is_file(), result.stdout)
        self.assertIn(
            f"X-Lumenosity-Version={_version()}\n", entry.read_text(encoding="utf-8")
        )


class VersionTypedOnceTests(unittest.TestCase):
    def _sources(self):
        for path in sorted((REPO_ROOT / "studio").rglob("*.py")):
            if path.name != "version.py" or path.parent.name != "studio":
                yield path
        yield REPO_ROOT / "install.sh"

    def test_version_string_is_not_typed_anywhere_else(self):
        pattern = re.compile(r"(?<![\d.])" + re.escape(_version()) + r"(?![\d])")
        offenders = []
        for path in self._sources():
            for number, line in enumerate(
                path.read_text(encoding="utf-8").splitlines(), 1
            ):
                if pattern.search(line):
                    offenders.append(f"{path.relative_to(REPO_ROOT)}:{number}")
        self.assertEqual(offenders, [], "version typed outside studio/version.py")

    def test_no_hard_coded_version_value_in_the_desktop_entry_or_about(self):
        install = (REPO_ROOT / "install.sh").read_text(encoding="utf-8")
        self.assertIsNone(re.search(r"X-Lumenosity-Version=\d", install))
        main = (REPO_ROOT / "studio" / "main.py").read_text(encoding="utf-8")
        self.assertIsNone(re.search(r"version\s*=\s*[\"']", main))


if __name__ == "__main__":
    unittest.main()
