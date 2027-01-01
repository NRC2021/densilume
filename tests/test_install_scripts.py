"""Issue #114 — install.sh and uninstall.sh keep the archive.

The archive (``archive.db`` and its ``-wal``/``-shm`` files) lives in
``~/.local/share/lumenosity/`` (issue #420), the folder that also holds the installed
``studio/`` package. An update replaces only ``studio/``; an uninstall
removes only ``studio/`` (and the folder once nothing else is in it), and
keeps the archive the way it keeps user settings.

Every test runs the real scripts with ``HOME`` (and the XDG folders)
pointed at a temporary scratch home, so nothing under the real home is
read or written. ``install.sh`` checks for GTK 4 + libadwaita before it
copies anything, so the tests skip where those are missing.

Issue: https://github.com/NRC2021/densilume/issues/114

Run from the repo root:

    python3 -m unittest tests.test_install_scripts -v
"""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from PIL import Image  # noqa: E402

from studio import archive_db  # noqa: E402

_GTK_PROBE = (
    "import gi; gi.require_version('Gtk','4.0'); gi.require_version('Adw','1'); "
    "from gi.repository import Gtk, Adw"
)


def _installer_can_run():
    if shutil.which("bash") is None:
        return False
    probe = subprocess.run(
        [sys.executable, "-c", _GTK_PROBE], capture_output=True, timeout=60
    )
    return probe.returncode == 0


INSTALLER_CAN_RUN = _installer_can_run()


def _scratch_parent():
    return "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None


@unittest.skipUnless(INSTALLER_CAN_RUN, "install.sh needs bash, GTK 4 and libadwaita")
class InstallKeepsArchiveTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp(prefix="densilume-home-", dir=_scratch_parent()))
        self.addCleanup(shutil.rmtree, self.home, ignore_errors=True)
        self.root = self.home / ".local" / "share" / "lumenosity"
        self.env = dict(os.environ)
        self.env.update({
            "HOME": str(self.home),
            "XDG_DATA_HOME": str(self.home / ".local" / "share"),
            "XDG_CONFIG_HOME": str(self.home / ".config"),
            "XDG_CACHE_HOME": str(self.home / ".cache"),
            "XDG_STATE_HOME": str(self.home / ".local" / "state"),
        })

    def run_script(self, name):
        result = subprocess.run(
            ["bash", str(REPO_ROOT / name)],
            env=self.env, cwd=str(self.home),
            capture_output=True, text=True, timeout=300,
        )
        self.assertEqual(
            result.returncode, 0,
            f"{name} failed:\n{result.stdout}\n{result.stderr}",
        )
        return result.stdout

    def make_archive(self):
        """An archive with a rated, tagged frame, at the default path."""
        roll = self.home / "scans" / "roll-01"
        roll.mkdir(parents=True)
        Image.new("RGB", (8, 8), (40, 80, 120)).save(roll / "frame01.tiff")
        path = self.root / "archive.db"
        self.root.mkdir(parents=True, exist_ok=True)
        with archive_db.open_archive(path) as db:
            report = db.ingest_folder(roll, project="Holiday")
            frame_id = db.frames(report["roll_id"])[0]["id"]
            db.set_rating(frame_id, 4)
            db.set_label(frame_id, "green")
            db.add_tag(frame_id, "beach")
        # Stand-ins for SQLite's write-ahead files: they must survive too.
        (self.root / "archive.db-wal").write_bytes(b"wal bytes")
        (self.root / "archive.db-shm").write_bytes(b"shm bytes")
        return path, frame_id

    def snapshot(self):
        return {
            name: (self.root / name).read_bytes()
            for name in ("archive.db", "archive.db-wal", "archive.db-shm")
        }

    def assert_archive_intact(self, path, frame_id, before):
        self.assertEqual(self.snapshot(), before)
        with archive_db.open_archive(path) as db:
            rating = db.rating(frame_id)
            self.assertEqual((rating["stars"], rating["label"]), (4, "green"))
            self.assertEqual(db.tags(frame_id), ["beach"])

    def test_reinstall_keeps_the_archive_and_replaces_studio(self):
        self.run_script("install.sh")
        studio = self.root / "studio"
        self.assertTrue((studio / "__main__.py").is_file())
        path, frame_id = self.make_archive()
        stale = studio / "stale_module_from_an_old_version.py"
        stale.write_text("# removed from the source tree since\n")
        before = self.snapshot()

        self.run_script("install.sh")

        self.assertFalse(stale.exists(), "the old studio/ copy was not replaced")
        self.assertTrue((studio / "__main__.py").is_file())
        self.assert_archive_intact(path, frame_id, before)

    def test_install_over_an_existing_archive_keeps_it(self):
        path, frame_id = self.make_archive()
        before = self.snapshot()

        self.run_script("install.sh")

        self.assertTrue((self.root / "studio" / "__main__.py").is_file())
        self.assert_archive_intact(path, frame_id, before)

    def test_uninstall_keeps_the_archive_and_says_so(self):
        self.run_script("install.sh")
        path, frame_id = self.make_archive()
        before = self.snapshot()

        output = self.run_script("uninstall.sh")

        self.assertFalse((self.root / "studio").exists())
        self.assertFalse((self.home / ".local" / "bin" / "lumenosity").exists())
        self.assert_archive_intact(path, frame_id, before)
        self.assertIn("your archive", output)

    def test_uninstall_without_an_archive_removes_the_folder(self):
        self.run_script("install.sh")

        output = self.run_script("uninstall.sh")

        self.assertFalse(self.root.exists())
        self.assertNotIn("your archive", output)


if __name__ == "__main__":
    unittest.main()
