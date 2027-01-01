"""Issue #420 — the first start copies your settings and archive to the new folders.

``studio.migrate_names.carry_over`` runs from ``studio.main.main`` before
the application object exists (Luz, 2026-12-30, asked for it to be its
own commit). These tests check that:

- the first start copies the settings folder (symlinks as symlinks) and
  the archive; the old folders stay byte-identical, with the same
  modification times; a marker is written into the new settings folder;
- a later start copies nothing again; a new settings folder that already
  exists gets only the files it lacks, and the marker last;
- a part that cannot be copied leaves nothing behind; for that run the
  app reads and saves it in the old folder, the window says so once, and
  the next start copies it, with the changes the fallback run made (the
  archive case is the one Luz asked for);
- two starts at once copy once; a start while another run is still
  using the old folders does not copy;
- the archive is copied through SQLite and checked; an archive with a
  hot journal is left as it is and used from the old folder;
- the cache and the converter tools are not copied;
- only ``main()`` runs the copy, before the app exists, and the window
  shows each note once.

Every test points HOME, the XDG folders and ``XDG_RUNTIME_DIR`` (where
the locks live) at a temporary home. A "start" that must be its own run
(a fallback holds a lock until its process exits) is a child process;
the others call ``carry_over`` directly. No window is presented.

Issue: https://github.com/NRC2021/densilume/issues/420

Run from the repo root:

    GTK_A11Y=none python3 -m unittest tests.test_carry_over -v
"""

import ast
import fcntl
import json
import os
import sqlite3
import subprocess
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from studio import app_dirs, archive_db, migrate_names  # noqa: E402
from studio.settings import Settings  # noqa: E402
from tests.test_lumenosity_name import home_env, make_home  # noqa: E402

try:
    import gi

    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    from gi.repository import Gtk  # noqa: F401

    GTK_AVAILABLE = True
except (ImportError, ValueError):  # pragma: no cover - env dependent
    GTK_AVAILABLE = False

SETTINGS = {"jpeg_quality": 80, "library_dir": "/films/2026"}
PRESET = {"name": "Warm", "ops": [{"op": "sharpen", "v": 1, "amount": 1.5}],
          "schema": "densilume.preset/1"}

#: One start of the app, as far as the copy goes: a child process with
#: the temporary home. It prints what it found as JSON, then does
#: ``argv[1]``: change a setting, add a project to the archive, or wait
#: for a line on stdin (holding whatever locks it took) before exiting.
START = (
    "import json, sys\n"
    "from studio import app_dirs, migrate_names\n"
    "notes = migrate_names.carry_over()\n"
    "out = {'notes': notes, 'fallback': app_dirs.fallback(),\n"
    "       'config': str(app_dirs.config_dir()), 'archive': str(app_dirs.archive_path())}\n"
    "action = sys.argv[1] if len(sys.argv) > 1 else ''\n"
    "if action == 'set-setting':\n"
    "    from studio.settings import Settings\n"
    "    s = Settings()\n"
    "    s.set('jpeg_quality', 55)\n"
    "    out['settings_path'] = str(s.path)\n"
    "if action == 'add-project':\n"
    "    from studio import archive_db\n"
    "    db = archive_db.open_archive()\n"
    "    db.add_project('Fallback roll')\n"
    "    out['archive_opened'] = str(db.path)\n"
    "    db.close()\n"
    "print(json.dumps(out), flush=True)\n"
    "if action == 'wait':\n"
    "    sys.stdin.readline()\n"
)


def start_env(home):
    env = home_env(home)
    env["XDG_RUNTIME_DIR"] = str(home / "run")
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def tree_state(root):
    """``{relative path: (kind, bytes or link target, mtime_ns)}`` under ``root``."""
    root = Path(root)
    state = {}
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root).as_posix()
        st = path.lstat()
        if path.is_symlink():
            state[rel] = ("link", os.readlink(path), st.st_mtime_ns)
        elif path.is_dir():
            state[rel] = ("dir", None, st.st_mtime_ns)
        else:
            state[rel] = ("file", path.read_bytes(), st.st_mtime_ns)
    return state


def make_archive(path, projects=("Roll one",)):
    """A real archive at ``path`` holding ``projects``."""
    path.parent.mkdir(parents=True, exist_ok=True)
    db = archive_db.open_archive(path=path)
    for name in projects:
        db.add_project(name)
    db.close()
    return path


def archive_projects(path):
    db = archive_db.open_archive(path=path)
    try:
        return sorted(row["name"] for row in db.projects())
    finally:
        db.close()


def pragmas(path):
    conn = sqlite3.connect(Path(path).as_uri() + "?mode=ro", uri=True)
    try:
        return [conn.execute(f"PRAGMA {name}").fetchone()[0]
                for name in ("application_id", "user_version")]
    finally:
        conn.close()


def leave_hot_journal(path):
    """Kill a child mid-transaction on ``path``, leaving a hot journal."""
    child = (
        "import os, sqlite3, sys\n"
        "c = sqlite3.connect(sys.argv[1], isolation_level=None)\n"
        "c.execute('PRAGMA cache_size=1')\n"
        "c.execute('CREATE TABLE IF NOT EXISTS filler(x)')\n"
        "c.execute('BEGIN')\n"
        "c.executemany('INSERT INTO filler VALUES (?)', [('x' * 900,)] * 400)\n"
        "os._exit(0)\n"
    )
    subprocess.run([sys.executable, "-c", child, str(path)], check=True, timeout=60)
    journal = Path(str(path) + "-journal")
    if not journal.is_file():
        raise AssertionError("the child left no journal")
    return journal


class CarryOverCase(unittest.TestCase):
    """A temporary home with the folders a user of the old version has."""

    def setUp(self):
        self.home = make_home(self)
        (self.home / "run").mkdir()
        patcher = mock.patch.dict(os.environ, start_env(self.home))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(app_dirs.set_fallback)
        self.old_config = self.home / ".config" / "densilume"
        self.new_config = self.home / ".config" / "lumenosity"
        self.old_data = self.home / ".local" / "share" / "densilume"
        self.new_data = self.home / ".local" / "share" / "lumenosity"

    def put_old_settings(self):
        (self.old_config / "presets").mkdir(parents=True)
        (self.old_config / "layouts").mkdir()
        (self.old_config / "settings.json").write_text(json.dumps(SETTINGS, indent=2) + "\n")
        (self.old_config / "presets" / "Warm.json").write_text(json.dumps(PRESET) + "\n")
        (self.old_config / "layouts" / "strip.json").write_text('{"name": "strip"}\n')
        (self.old_config / "profiles").mkdir()
        (self.old_config / "profiles" / "user-evening.json").write_text(
            '{"schema": "densilume.profile/1", "id": "user-evening"}\n'
        )
        os.symlink("presets/Warm.json", self.old_config / "favourite.json")

    def put_old_archive(self, projects=("Roll one",)):
        return make_archive(self.old_data / "archive.db", projects)

    def start(self, action="", wait=False):
        """One start in a child process: its report (or the process, when ``wait``)."""
        argv = [sys.executable, "-c", START] + ([action] if action else [])
        if wait:
            process = subprocess.Popen(
                argv + ["wait"] if not action else argv[:-1] + ["wait"],
                env=start_env(self.home), cwd=str(REPO_ROOT),
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            self.addCleanup(process.kill)
            line = process.stdout.readline()
            self.assertTrue(line, process.stderr.read() if process.poll() is not None else "")
            return process, json.loads(line)
        result = subprocess.run(
            argv, env=start_env(self.home), cwd=str(REPO_ROOT),
            capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout.splitlines()[-1])

    def read_only(self, folder):
        """Make ``folder`` read-only until the end of the test (or ``writable``)."""
        folder.mkdir(parents=True, exist_ok=True)
        folder.chmod(0o555)
        self.addCleanup(folder.chmod, 0o755)

    def settings_note(self, reason):
        return migrate_names.SETTINGS_COPY_FAILED.format(
            new="~/.config/lumenosity/", reason=reason, old="~/.config/densilume/"
        )

    def archive_note(self, reason):
        return migrate_names.ARCHIVE_COPY_FAILED.format(
            new="~/.local/share/lumenosity/", reason=reason, old="~/.local/share/densilume/"
        )


class FirstStartTests(CarryOverCase):
    """The settings and the archive are copied once; the old folders stay as they were."""

    def test_the_first_start_copies_the_settings_and_the_archive(self):
        self.put_old_settings()
        self.put_old_archive(("Roll one", "Roll two"))
        old_config, old_data = tree_state(self.old_config), tree_state(self.old_data)

        notes = migrate_names.carry_over()

        self.assertEqual(notes, [])
        self.assertEqual(app_dirs.fallback(), {"config": False, "archive": False})
        for rel in ("settings.json", "presets/Warm.json", "layouts/strip.json",
                    "profiles/user-evening.json"):
            self.assertEqual(
                (self.new_config / rel).read_bytes(), (self.old_config / rel).read_bytes(), rel
            )
        self.assertTrue((self.new_config / "favourite.json").is_symlink())
        self.assertEqual(os.readlink(self.new_config / "favourite.json"), "presets/Warm.json")
        marker = json.loads((self.new_config / migrate_names.MARKER_NAME).read_text())
        self.assertEqual(marker["copied_from"], str(self.old_config))
        self.assertEqual(archive_projects(self.new_data / "archive.db"), ["Roll one", "Roll two"])
        self.assertEqual(pragmas(self.new_data / "archive.db"), pragmas(self.old_data / "archive.db"))
        self.assertEqual(tree_state(self.old_config), old_config)
        self.assertEqual(tree_state(self.old_data), old_data)
        self.assertEqual(sorted(p.name for p in self.new_data.iterdir()), ["archive.db"])
        self.assertEqual(
            sorted(p.name for p in self.new_config.parent.iterdir()), ["densilume", "lumenosity"]
        )
        # The app now reads them from the new folders.
        self.assertEqual(Settings().path, self.new_config / "settings.json")
        self.assertEqual(Settings().get("jpeg_quality"), 80)
        self.assertEqual(archive_db.default_path(), self.new_data / "archive.db")

    def test_a_later_start_copies_nothing_again(self):
        self.put_old_settings()
        self.put_old_archive()
        migrate_names.carry_over()
        self.assertTrue((self.new_config / "settings.json").is_file(), "the first start copied nothing")
        self.assertTrue((self.new_data / "archive.db").is_file(), "the first start copied nothing")
        new_config, new_data = tree_state(self.new_config), tree_state(self.new_data)
        (self.old_config / "settings.json").write_text('{"jpeg_quality": 10}\n')
        make_archive(self.old_data / "archive.db", ("Later roll",))

        self.assertEqual(migrate_names.carry_over(), [])

        self.assertEqual(tree_state(self.new_config), new_config)
        self.assertEqual(tree_state(self.new_data), new_data)

    def test_an_existing_new_folder_gets_only_the_files_it_lacks(self):
        self.put_old_settings()
        (self.new_config / "presets").mkdir(parents=True)
        (self.new_config / "settings.json").write_text('{"jpeg_quality": 95}\n')
        (self.new_config / "presets" / "Warm.json").write_text('{"mine": true}\n')

        self.assertEqual(migrate_names.carry_over(), [])

        self.assertEqual((self.new_config / "settings.json").read_text(), '{"jpeg_quality": 95}\n')
        self.assertEqual((self.new_config / "presets" / "Warm.json").read_text(), '{"mine": true}\n')
        self.assertEqual(
            (self.new_config / "layouts" / "strip.json").read_bytes(),
            (self.old_config / "layouts" / "strip.json").read_bytes(),
        )
        self.assertTrue((self.new_config / "favourite.json").is_symlink())
        self.assertTrue((self.new_config / migrate_names.MARKER_NAME).is_file())

    def test_nothing_to_copy_writes_nothing(self):
        self.assertEqual(migrate_names.carry_over(), [])
        self.assertFalse(self.new_config.exists())
        self.assertFalse(self.new_data.exists())

    def test_the_cache_and_the_converter_tools_are_not_copied(self):
        self.put_old_settings()
        cache = self.home / ".cache" / "densilume" / "preview.tiff"
        cache.parent.mkdir(parents=True)
        cache.write_bytes(b"II*\x00 preview")
        tool = self.home / ".local" / "opt" / "densilume" / "bin" / "minilab"
        tool.parent.mkdir(parents=True)
        tool.write_text("#!/bin/sh\n")
        tools_before = tree_state(tool.parent.parent)

        self.assertEqual(migrate_names.carry_over(), [])

        self.assertTrue((self.new_config / "settings.json").is_file(), "the settings were not copied")
        self.assertFalse((self.home / ".cache" / "lumenosity").exists())
        self.assertFalse((self.home / ".local" / "opt" / "lumenosity").exists())
        self.assertEqual(tree_state(tool.parent.parent), tools_before)
        self.assertEqual(cache.read_bytes(), b"II*\x00 preview")


@unittest.skipIf(os.geteuid() == 0, "read-only folders do not stop root")
class FallbackTests(CarryOverCase):
    """A part that cannot be copied is used from the old folder for that run."""

    def test_settings_that_cannot_be_copied_are_used_from_the_old_folder(self):
        self.put_old_settings()
        self.read_only(self.home / ".config")

        first = self.start("set-setting")

        self.assertEqual(first["notes"], [self.settings_note("permission denied")])
        self.assertEqual(first["fallback"], {"config": True, "archive": False})
        self.assertEqual(first["settings_path"], str(self.old_config / "settings.json"))
        self.assertEqual(json.loads((self.old_config / "settings.json").read_text())["jpeg_quality"], 55)
        self.assertFalse(self.new_config.exists())
        self.assertEqual(sorted(p.name for p in (self.home / ".config").iterdir()), ["densilume"])

        (self.home / ".config").chmod(0o755)
        second = self.start()

        self.assertEqual(second["notes"], [])
        self.assertEqual(second["config"], str(self.new_config))
        self.assertEqual(json.loads((self.new_config / "settings.json").read_text())["jpeg_quality"], 55)

    def test_a_file_that_cannot_be_read_stops_the_settings_copy_and_leaves_nothing(self):
        self.put_old_settings()
        unreadable = self.old_config / "presets" / "Warm.json"
        unreadable.chmod(0o000)
        self.addCleanup(unreadable.chmod, 0o644)

        notes = migrate_names.carry_over()

        self.assertEqual(notes, [self.settings_note("permission denied")])
        self.assertEqual(app_dirs.fallback(), {"config": True, "archive": False})
        self.assertEqual(app_dirs.config_dir(), self.old_config)
        self.assertEqual(sorted(p.name for p in (self.home / ".config").iterdir()), ["densilume"])

    def test_an_archive_change_made_in_a_fallback_run_is_in_the_new_archive_after_the_next_start(self):
        """Luz, 2026-12-30: nothing a fallback run saves is left behind."""
        self.put_old_archive()
        self.read_only(self.home / ".local" / "share")

        first = self.start("add-project")

        self.assertEqual(first["notes"], [self.archive_note("permission denied")])
        self.assertEqual(first["fallback"], {"config": False, "archive": True})
        self.assertEqual(first["archive_opened"], str(self.old_data / "archive.db"))
        self.assertFalse(self.new_data.exists())
        after_first = tree_state(self.old_data)

        (self.home / ".local" / "share").chmod(0o755)
        second = self.start()

        self.assertEqual(second["notes"], [])
        self.assertEqual(second["archive"], str(self.new_data / "archive.db"))
        self.assertEqual(
            archive_projects(self.new_data / "archive.db"), ["Fallback roll", "Roll one"]
        )
        self.assertEqual(tree_state(self.old_data), after_first)

    def test_an_archive_with_a_hot_journal_is_left_as_it_is_and_used_from_the_old_folder(self):
        archive = self.put_old_archive()
        journal = leave_hot_journal(archive)
        before = tree_state(self.old_data)

        notes = migrate_names.carry_over()

        self.assertEqual(notes, [self.archive_note("attempt to write a readonly database")])
        self.assertEqual(app_dirs.fallback(), {"config": False, "archive": True})
        self.assertEqual(archive_db.default_path(), archive)
        self.assertEqual(tree_state(self.old_data), before)
        self.assertTrue(journal.is_file())
        self.assertEqual(list(self.new_data.iterdir()) if self.new_data.exists() else [], [])

    def test_a_start_while_another_run_uses_the_old_folders_does_not_copy(self):
        self.put_old_settings()
        self.read_only(self.home / ".config")
        running, report = self.start(wait=True)
        self.assertEqual(report["fallback"]["config"], True)
        (self.home / ".config").chmod(0o755)

        second = self.start()

        self.assertEqual(second["notes"], [self.settings_note(migrate_names.STILL_IN_USE_REASON)])
        self.assertEqual(second["config"], str(self.old_config))
        self.assertFalse(self.new_config.exists())

        running.communicate("\n", timeout=60)
        third = self.start()

        self.assertEqual(third["notes"], [])
        self.assertTrue((self.new_config / migrate_names.MARKER_NAME).is_file())


class TwoStartsTests(CarryOverCase):
    """Two starts at once (Open With can start two) copy once, and both succeed."""

    def test_two_starts_at_once_copy_once(self):
        self.put_old_settings()
        self.put_old_archive()
        lock = os.open(self.home / "run" / migrate_names.COPY_LOCK_NAME, os.O_RDWR | os.O_CREAT)
        self.addCleanup(os.close, lock)
        fcntl.flock(lock, fcntl.LOCK_EX)
        starts = [
            subprocess.Popen(
                [sys.executable, "-c", START], env=start_env(self.home), cwd=str(REPO_ROOT),
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            for _ in range(2)
        ]
        for process in starts:
            self.addCleanup(process.kill)
        time.sleep(1.0)
        self.assertEqual([p.poll() for p in starts], [None, None], "a start did not wait for the lock")
        self.assertFalse(self.new_config.exists())

        fcntl.flock(lock, fcntl.LOCK_UN)
        reports = []
        for process in starts:
            out, err = process.communicate(timeout=120)
            self.assertEqual(process.returncode, 0, err)
            reports.append(json.loads(out.splitlines()[-1]))

        self.assertEqual([r["notes"] for r in reports], [[], []])
        self.assertEqual(
            sorted(p.name for p in self.new_config.iterdir()),
            sorted([migrate_names.MARKER_NAME, "favourite.json", "layouts", "presets", "profiles",
                    "settings.json"]),
        )
        self.assertEqual(sorted(p.name for p in (self.home / ".config").iterdir()), ["densilume", "lumenosity"])
        self.assertEqual(archive_projects(self.new_data / "archive.db"), ["Roll one"])


class OnlyMainCopiesTests(unittest.TestCase):
    """The copy runs in ``main()``, before the app exists, and nowhere else."""

    def test_only_main_calls_the_copy_and_before_the_app_exists(self):
        callers = []
        for path in sorted((REPO_ROOT / "studio").rglob("*.py")):
            if path.name == "migrate_names.py":
                continue
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for function in ast.walk(tree):
                if not isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                for node in ast.walk(function):
                    if isinstance(node, ast.Attribute) and node.attr == "carry_over":
                        callers.append(f"{path.relative_to(REPO_ROOT)}:{function.name}")
        self.assertEqual(sorted(set(callers)), ["studio/main.py:main"])

        tree = ast.parse((REPO_ROOT / "studio" / "main.py").read_text(encoding="utf-8"))
        main = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "main")
        order = [
            node.func.attr if isinstance(node.func, ast.Attribute) else node.func.id
            for node in ast.walk(main)
            if isinstance(node, ast.Call) and isinstance(node.func, (ast.Attribute, ast.Name))
            and (getattr(node.func, "attr", None) == "carry_over"
                 or getattr(node.func, "id", None) == "StudioApp")
        ]
        self.assertEqual(order, ["carry_over", "StudioApp"])

    @unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
    def test_main_hands_the_notes_to_the_app(self):
        import studio.main as main_module

        calls = []

        class FakeApp:
            def __init__(self, notes=()):
                calls.append(("StudioApp", list(notes)))

            def run(self, argv):
                calls.append(("run",))
                return 0

        def carry_over():
            calls.append(("carry_over",))
            return ["a note"]

        with mock.patch.object(main_module.migrate_names, "carry_over", carry_over), \
                mock.patch.object(main_module, "StudioApp", FakeApp):
            self.assertEqual(main_module.main(), 0)

        self.assertEqual(calls, [("carry_over",), ("StudioApp", ["a note"]), ("run",)])


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class NotesShownTests(unittest.TestCase):
    """The app hands the notes to its window, which shows each once."""

    @classmethod
    def setUpClass(cls):
        if not Gtk.init_check():
            raise unittest.SkipTest("no display available for GUI tests")

    def setUp(self):
        self.home = make_home(self)
        patcher = mock.patch.dict(os.environ, start_env(self.home))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_the_window_shows_each_note_once(self):
        import studio.ui.convert_page as convert_module
        import studio.ui.queue_page as queue_module
        from studio.ui.window import StudioWindow
        from tests.startup_support import stub_startup_probes, wait_for_startup
        from tests.test_lumenosity_name import fake_adapters

        stub_startup_probes(self)
        with mock.patch.object(convert_module, "get_all_adapters", fake_adapters), \
                mock.patch.object(queue_module, "get_all_adapters", fake_adapters), \
                mock.patch.object(StudioWindow, "show_toast") as shown:
            window = StudioWindow(
                settings=Settings(path=self.home / "settings.json"), notes=["first", "second"]
            )
            self.addCleanup(window.destroy)
            self.assertTrue(wait_for_startup(window), "startup never finished")
        self.assertEqual([c.args for c in shown.call_args_list], [("first",), ("second",)])

    def test_the_app_gives_its_notes_to_the_window_it_makes(self):
        import studio.main as main_module

        made = []

        class FakeWindow:
            def __init__(self, application=None, notes=()):
                made.append(list(notes))

            def present(self):
                pass

        app = main_module.StudioApp(notes=["a note"])
        with mock.patch.object(main_module, "StudioWindow", FakeWindow):
            app.do_activate()
            app.do_activate()
        self.assertEqual(made, [["a note"]])


if __name__ == "__main__":
    unittest.main()
