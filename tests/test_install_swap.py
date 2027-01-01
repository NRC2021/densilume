"""Issue #390 — install.sh keeps the old version until the new one is ready.

The installer copies the new ``studio/`` beside the installed one, checks
it, and only then swaps them. A copy that fails partway, an incomplete
copy, or a swap that fails must leave the previous version in place and
complete, with a non-zero exit and a plain message. Failures are
simulated with a fake ``cp`` / ``mv`` first on ``PATH`` (the production
script has no test hooks).

Issue #419 (Luz, reviewing #417): an update that is killed can leave
``.studio.new`` and ``.studio.old`` behind. ``uninstall.sh`` removes them,
including a ``.studio.old`` that is a link whose target has gone, and does
not call them the archive (``UninstallAfterAKilledUpdateTests``).

Every test runs the real script with ``HOME`` and the XDG folders pointed
at a temporary scratch home, so nothing under the real home is touched.

Issues: https://github.com/NRC2021/densilume/issues/390 and
https://github.com/NRC2021/densilume/issues/419

Run from the repo root:

    python3 -m unittest tests.test_install_swap -v
"""

import hashlib
import os
import shutil
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

from tests.test_install_scripts import INSTALLER_CAN_RUN, REPO_ROOT, _scratch_parent

REAL_CP = shutil.which("cp") or "/usr/bin/cp"
REAL_MV = shutil.which("mv") or "/usr/bin/mv"

# Fake tools. Each passes everything through to the real tool except the
# one call it is told to break (the copy target is the staging folder, or
# the installed studio/ itself for an installer without staging) (MODE is set per test through the env).
CP_SHIM = f"""#!/bin/bash
last="${{@: -1}}"
case "$last" in
  */.studio.new|*/lumenosity/studio)
    case "$SHIM_MODE" in
      cp_partial)   # copies one file, then dies like a full disk
        mkdir -p "$last"; echo "half" > "$last/__main__.py"
        echo "cp: error writing: No space left on device" >&2; exit 1 ;;
      cp_incomplete)  # "succeeds" but one file is missing
        {REAL_CP} "$@" || exit $?
        rm -f "$last/archive_db.py"; exit 0 ;;
    esac ;;
esac
exec {REAL_CP} "$@"
"""

MV_SHIM = f"""#!/bin/bash
src="${{@: -2:1}}"; dst="${{@: -1}}"
case "$SHIM_MODE" in
  mv_aside)    # moving the installed copy aside fails
    case "$dst" in */.studio.old) echo "mv: failed" >&2; exit 1 ;; esac ;;
  mv_into)     # moving the new copy into place fails
    case "$src" in */.studio.new) echo "mv: failed" >&2; exit 1 ;; esac ;;
  mv_into_and_back)  # ... and putting the old one back fails too
    case "$src" in */.studio.new|*/.studio.old) echo "mv: failed" >&2; exit 1 ;; esac ;;
esac
exec {REAL_MV} "$@"
"""


def _digest_tree(root):
    """Relative path -> sha256 for every file under root (bytecode caches
    the installer's adapter probe writes afterwards are not part of the copy)."""
    out = {}
    for path in sorted(Path(root).rglob("*")):
        if path.is_file() and "__pycache__" not in path.parts:
            out[str(path.relative_to(root))] = hashlib.sha256(path.read_bytes()).hexdigest()
    return out


class ScratchHomeCase(unittest.TestCase):
    """A scratch home with the fake tools ready, and helpers for its files."""

    def setUp(self):
        self.home = Path(tempfile.mkdtemp(prefix="densilume-home-", dir=_scratch_parent()))
        self.addCleanup(shutil.rmtree, self.home, ignore_errors=True)
        self.root = self.home / ".local" / "share" / "lumenosity"
        self.studio = self.root / "studio"
        self.launcher = self.home / ".local" / "bin" / "lumenosity"
        self.shims = self.home / "shims"
        self.shims.mkdir()
        for name, body in (("cp", CP_SHIM), ("mv", MV_SHIM)):
            shim = self.shims / name
            shim.write_text(body)
            shim.chmod(shim.stat().st_mode | stat.S_IXUSR)
        self.env = dict(os.environ)
        self.env.update({
            "HOME": str(self.home),
            "XDG_DATA_HOME": str(self.home / ".local" / "share"),
            "XDG_CONFIG_HOME": str(self.home / ".config"),
            "XDG_CACHE_HOME": str(self.home / ".cache"),
            "XDG_STATE_HOME": str(self.home / ".local" / "state"),
        })

    def install(self, shim_mode=None):
        env = dict(self.env)
        if shim_mode:
            env["PATH"] = f"{self.shims}{os.pathsep}{env['PATH']}"
            env["SHIM_MODE"] = shim_mode
        return subprocess.run(
            ["bash", str(REPO_ROOT / "install.sh")],
            env=env, cwd=str(self.home), capture_output=True, text=True, timeout=300,
        )

    def install_ok(self, shim_mode=None):
        result = self.install(shim_mode)
        self.assertEqual(result.returncode, 0, f"{result.stdout}\n{result.stderr}")
        return result

    def put_user_data(self):
        """Archive, its companion files and settings, as a user would have."""
        self.root.mkdir(parents=True, exist_ok=True)
        (self.root / "archive.db").write_bytes(b"archive bytes \x00\x01")
        (self.root / "archive.db-wal").write_bytes(b"wal bytes")
        (self.root / "archive.db-shm").write_bytes(b"shm bytes")
        cfg = self.home / ".config" / "lumenosity"
        cfg.mkdir(parents=True, exist_ok=True)
        (cfg / "settings.json").write_text('{"theme": "dark"}\n')

    def user_data(self):
        cfg = self.home / ".config" / "lumenosity" / "settings.json"
        return (
            [(self.root / n).read_bytes() for n in
             ("archive.db", "archive.db-wal", "archive.db-shm")],
            cfg.read_bytes(),
        )

    def assert_no_leftovers(self):
        # lexists: a link whose target has gone counts as left behind too.
        self.assertFalse(os.path.lexists(self.root / ".studio.new"))
        self.assertFalse(os.path.lexists(self.root / ".studio.old"))

    def assert_previous_version_intact(self, before):
        self.assertEqual(_digest_tree(self.studio), before)
        self.assertTrue((self.studio / "__main__.py").is_file())
        self.assertTrue(self.launcher.is_file())
        self.assert_no_leftovers()


@unittest.skipUnless(INSTALLER_CAN_RUN, "install.sh needs bash, GTK 4 and libadwaita")
class InstallSwapTests(ScratchHomeCase):
    def installed_with_stale_file(self):
        self.install_ok()
        (self.studio / "stale_from_old_version.py").write_text("# old\n")
        self.put_user_data()
        return _digest_tree(self.studio)

    # -- normal paths -----------------------------------------------------

    def test_install_and_repeat_install_give_the_same_files(self):
        self.install_ok()
        first = _digest_tree(self.studio)
        launcher = self.launcher.read_bytes()
        self.assertTrue((self.studio / "__main__.py").is_file())
        source = {
            str(p.relative_to(REPO_ROOT / "studio"))
            for p in (REPO_ROOT / "studio").rglob("*")
            if p.is_file() and "__pycache__" not in p.parts
        }
        self.assertEqual(set(first), source)
        self.assert_no_leftovers()

        self.install_ok()

        self.assertEqual(_digest_tree(self.studio), first)
        self.assertEqual(self.launcher.read_bytes(), launcher)
        self.assertTrue(self.launcher.stat().st_mode & stat.S_IXUSR)
        self.assert_no_leftovers()

    def test_files_the_new_version_no_longer_has_are_gone(self):
        before = self.installed_with_stale_file()
        stale = self.studio / "stale_from_old_version.py"
        nested = self.studio / "gone_pkg"
        nested.mkdir()
        (nested / "old.py").write_text("# old\n")
        self.assertTrue(stale.exists())

        result = self.install_ok()

        self.assertFalse(stale.exists())
        self.assertFalse(nested.exists())
        self.assertNotIn("stale_from_old_version.py", _digest_tree(self.studio))
        self.assertEqual(len(_digest_tree(self.studio)), len(before) - 1)
        self.assert_no_leftovers()
        self.assertIn("installed", result.stdout)

    def test_archive_and_settings_are_byte_identical_after_update(self):
        self.installed_with_stale_file()
        before = self.user_data()

        self.install_ok()

        self.assertEqual(self.user_data(), before)

    # -- failures keep the previous version --------------------------------

    def assert_failed_and_kept(self, mode, message):
        before = self.installed_with_stale_file()
        data = self.user_data()

        result = self.install(mode)

        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn(message, result.stderr)
        self.assert_previous_version_intact(before)
        self.assertEqual(self.user_data(), data)
        return result

    def test_copy_that_fails_partway_leaves_the_previous_version_working(self):
        result = self.assert_failed_and_kept("cp_partial", "Nothing was changed")
        self.assertIn("previous installation is still in place", result.stderr)

    def test_incomplete_copy_is_caught_before_the_swap(self):
        result = self.assert_failed_and_kept("cp_incomplete", "incomplete")
        self.assertIn("Nothing was changed", result.stderr)

    def test_failure_to_move_the_old_version_aside_changes_nothing(self):
        self.assert_failed_and_kept("mv_aside", "Nothing was changed")

    def test_swap_that_fails_puts_the_previous_version_back(self):
        result = self.assert_failed_and_kept("mv_into", "was put back")
        self.assertNotIn("could not be put back", result.stderr)

    def test_swap_and_restore_both_failing_says_where_the_old_copy_is(self):
        before = self.installed_with_stale_file()

        result = self.install("mv_into_and_back")

        self.assertNotEqual(result.returncode, 0)
        self.assertIn(str(self.root / ".studio.old"), result.stderr)
        self.assertEqual(_digest_tree(self.root / ".studio.old"), before)

    def test_rerun_after_an_interrupted_swap_restores_then_updates(self):
        """Killed between the two renames: studio/ is gone, .studio.old holds it."""
        self.install_ok()
        good = _digest_tree(self.studio)
        self.studio.rename(self.root / ".studio.old")
        (self.root / ".studio.new").mkdir()
        (self.root / ".studio.new" / "junk").write_text("x")

        self.install_ok()

        self.assertEqual(_digest_tree(self.studio), good)
        self.assert_no_leftovers()

    def test_a_broken_studio_link_does_not_stay_behind_after_an_update(self):
        """Luz, reviewing #417: the link went to .studio.old and stayed there (#419)."""
        self.root.mkdir(parents=True)
        os.symlink(self.home / "gone", self.studio)

        self.install_ok()

        self.assertTrue((self.studio / "__main__.py").is_file())
        self.assertFalse(self.studio.is_symlink())
        self.assert_no_leftovers()

    def test_first_install_failing_leaves_no_half_installed_studio(self):
        result = self.install("cp_partial")

        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.studio.exists())
        self.assert_no_leftovers()


@unittest.skipUnless(INSTALLER_CAN_RUN, "install.sh needs bash, GTK 4 and libadwaita")
class UninstallAfterAKilledUpdateTests(ScratchHomeCase):
    """uninstall.sh removes what an update that did not finish left (#419).

    Luz, reviewing #417: a killed update can leave ``.studio.new`` (the
    half-made new copy) and ``.studio.old`` (the previous version, moved
    aside). They are program files: the uninstaller removes them, says so,
    and does not call them the archive.
    """

    def setUp(self):
        super().setUp()
        self.new = self.root / ".studio.new"
        self.old = self.root / ".studio.old"

    def uninstall(self):
        return subprocess.run(
            ["bash", str(REPO_ROOT / "uninstall.sh")],
            env=self.env, cwd=str(self.home), capture_output=True, text=True, timeout=120,
        )

    def uninstall_ok(self):
        result = self.uninstall()
        self.assertEqual(result.returncode, 0, f"{result.stdout}\n{result.stderr}")
        return result

    def killed_between_the_renames(self):
        """The state a kill between the swap's two renames leaves: the
        previous version in .studio.old, the new one in .studio.new."""
        self.install_ok()
        shutil.copytree(self.studio, self.new)
        self.studio.rename(self.old)

    def test_both_leftovers_are_removed_and_not_called_the_archive(self):
        self.killed_between_the_renames()

        result = self.uninstall_ok()

        self.assertFalse(os.path.lexists(self.new), result.stdout)
        self.assertFalse(os.path.lexists(self.old), result.stdout)
        self.assertIn(f"Removed:   {self.new}", result.stdout)
        self.assertIn(f"Removed:   {self.old}", result.stdout)
        self.assertFalse(self.root.exists(), "the folder held only program files")
        self.assertNotIn("your archive", result.stdout)
        self.assertFalse(self.launcher.exists())

    def test_archive_and_settings_stay_byte_identical(self):
        self.killed_between_the_renames()
        self.put_user_data()
        before = self.user_data()

        result = self.uninstall_ok()

        self.assertFalse(os.path.lexists(self.new), result.stdout)
        self.assertFalse(os.path.lexists(self.old), result.stdout)
        self.assertEqual(self.user_data(), before)
        self.assertEqual(
            sorted(p.name for p in self.root.iterdir()),
            ["archive.db", "archive.db-shm", "archive.db-wal"],
        )
        self.assertIn("your archive", result.stdout)

    def test_a_dangling_link_left_as_studio_old_is_removed_and_named(self):
        """When the installed studio was a link whose target had gone,
        install.sh moves that link to .studio.old and its -e test never
        removes it. The uninstaller does, and names where it pointed."""
        self.install_ok()
        gone = self.home / "checkout-that-was-deleted" / "studio"
        os.symlink(gone, self.old)

        result = self.uninstall_ok()

        self.assertFalse(os.path.lexists(self.old), result.stdout)
        self.assertIn(f"Removed:   {self.old}", result.stdout)
        self.assertIn(str(gone), result.stdout)
        self.assertFalse(os.path.lexists(gone))
        self.assertFalse(self.root.exists(), "the folder held only program files")
        self.assertNotIn("your archive", result.stdout)

    def test_a_leftover_link_goes_but_never_what_it_points_to(self):
        self.install_ok()
        target = self.home / "elsewhere" / "studio"
        target.mkdir(parents=True)
        (target / "keep.py").write_bytes(b"# not the app's to delete\n")
        os.symlink(target, self.old)

        result = self.uninstall_ok()

        self.assertFalse(os.path.lexists(self.old), result.stdout)
        self.assertEqual((target / "keep.py").read_bytes(), b"# not the app's to delete\n")

    @unittest.skipIf(os.geteuid() == 0, "root can delete from a read-only folder")
    def test_a_leftover_that_cannot_be_removed_is_a_warning(self):
        self.killed_between_the_renames()
        locked = self.old / "locked"
        locked.mkdir()
        (locked / "file").write_text("x")
        locked.chmod(0o555)
        self.addCleanup(locked.chmod, 0o755)

        result = self.uninstall_ok()

        self.assertIn("WARNING", result.stderr)
        self.assertIn(str(self.old), result.stderr)
        self.assertFalse(os.path.lexists(self.new))
        self.assertFalse(self.launcher.exists(), "the uninstall stopped early")
        self.assertNotIn("your archive", result.stdout)


if __name__ == "__main__":
    unittest.main()
