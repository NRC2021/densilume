"""The one-time copy of your settings and archive to the new folders (issue #420).

Before the rename the app kept its settings (``settings.json``, presets,
layouts) in ``~/.config/<old name>/`` and its archive (``archive.db``) in
``$XDG_DATA_HOME/<old name>/``. :func:`carry_over` copies both to the
new folders the first time the renamed app starts. It runs from
:func:`studio.main.main`, BEFORE the application object exists, so no
window, settings file or archive connection is open while it works.

The old folders are only ever read: nothing in them is written, renamed
or removed, so the version from before the rename keeps working on them
(River, 2026-12-27; Luz, 2026-12-30).

- **Settings.** The old folder is copied (symlinks as symlinks) into a
  staging folder beside the new one, a marker (:data:`MARKER_NAME`) is
  written into it, and the staging folder is renamed to the new folder:
  the new folder appears complete or not at all. When the new folder
  already exists, only the files it lacks are copied and the marker is
  written last. A part whose new folder holds the marker, or that has no
  old folder, is skipped.
- **Archive.** The old archive is read through a read-only SQLite
  connection and copied with SQLite's backup API into a temporary file
  beside the new one; the copy is checked (``PRAGMA integrity_check``,
  the same ``application_id`` and ``user_version`` as the old file) and
  only then renamed to ``archive.db``. So a new ``archive.db`` only ever
  exists complete, and it is the archive part's own marker: the part is
  skipped when it exists, or when there is no old archive.
- **Not copied.** The cache (preview files are made again) and the
  converter tools (still read where they are: :func:`studio.app_dirs.find_tool`).

When a part cannot be copied, nothing of it is left behind, and for the
rest of that run the app reads and saves that part in the OLD folder
(:func:`studio.app_dirs.set_fallback`); the window then says so once
(:data:`SETTINGS_COPY_FAILED`, :data:`ARCHIVE_COPY_FAILED`) and the next
start tries again, copying whatever the fallback run changed.

Two starts at once (Open With can start two) are kept apart by an
exclusive lock (:data:`COPY_LOCK_NAME`, in ``$XDG_RUNTIME_DIR``, else in
the cache folder). A run that falls back holds a shared lock
(:data:`OLD_FOLDERS_LOCK_NAME`) until it exits; a start that finds that
lock held does not copy (the other run is still saving in the old
folders, and its changes would be left behind) and uses the old folders
too.

Stdlib only, no GTK. Never raises: every failure becomes a fallback and
a note.

Issue: https://github.com/NRC2021/densilume/issues/420
"""

import errno
import fcntl
import json
import os
import re
import shutil
import sqlite3
import time
from pathlib import Path

from . import app_dirs
from .version import VERSION

#: Written into the new settings folder once the copy is complete: JSON
#: naming the folder it was copied from, when, and by which version.
MARKER_NAME = ".copied-from-old-name"

#: The exclusive lock two starts take in turn around the copy.
COPY_LOCK_NAME = "lumenosity-copy.lock"

#: Held (shared) for its whole run by a run that uses the old folders.
OLD_FOLDERS_LOCK_NAME = "lumenosity-old-folders.lock"

#: What the window says, once, when the settings could not be copied.
SETTINGS_COPY_FAILED = (
    "Couldn't copy your settings to {new} ({reason}). "
    "Using {old} for now; trying again at the next start."
)

#: What the window says, once, when the archive could not be copied.
ARCHIVE_COPY_FAILED = (
    "Couldn't copy your archive to {new} ({reason}). "
    "Using {old} for now; trying again at the next start."
)

#: The reason given when another run is still using the old folders.
STILL_IN_USE_REASON = "another Lumenosity window is still using the old folder"

#: The file descriptor of the shared old-folders lock, kept open (and so
#: held) until the process exits. None when this run holds none.
_held_old_folders_lock = None


def _lock_folder():
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    if runtime and os.path.isdir(runtime):
        return Path(runtime)
    return app_dirs.cache_dir()


def _open_lock(name):
    folder = _lock_folder()
    folder.mkdir(parents=True, exist_ok=True)
    return os.open(folder / name, os.O_RDWR | os.O_CREAT, 0o600)


#: The OS's words in an error text such as ``[Errno 13] Permission denied: 'x'``.
_ERRNO_TEXT = re.compile(r"\[Errno \d+\] ([^:]+)")


def _reason(exc):
    """A short reason for a message: the OS's words, or the error's text.

    ``shutil.copytree`` gathers the failures of single files into one
    ``shutil.Error`` holding ``(source, target, text)`` entries; the first
    entry's OS words are the reason.
    """
    if isinstance(exc, shutil.Error) and exc.args and isinstance(exc.args[0], list):
        entries = exc.args[0]
        text = str(entries[0][-1]) if entries and entries[0] else ""
        match = _ERRNO_TEXT.search(text)
        text = (match.group(1) if match else text).strip()
        return text[0].lower() + text[1:] if text else "a file could not be copied"
    if isinstance(exc, OSError) and exc.strerror:
        return exc.strerror[0].lower() + exc.strerror[1:]
    text = str(exc).strip()
    return text or type(exc).__name__


def _marker_text(source):
    return json.dumps(
        {
            "copied_from": str(source),
            "time": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "by": f"Lumenosity {VERSION}",
        },
        indent=2,
    ) + "\n"


def _write_marker(folder, source):
    marker = Path(folder) / MARKER_NAME
    tmp = marker.with_name(marker.name + ".tmp")
    tmp.write_text(_marker_text(source), encoding="utf-8")
    os.replace(tmp, marker)


def settings_copied():
    """True when the settings part needs no copy: done, or nothing to copy."""
    new, old = app_dirs.new_config_dir(), app_dirs.legacy_config_dir()
    return (new / MARKER_NAME).exists() or not old.is_dir()


def archive_copied():
    """True when the archive part needs no copy: done, or nothing to copy."""
    new, old = app_dirs.new_archive_path(), app_dirs.legacy_archive_path()
    return os.path.lexists(new) or not old.is_file()


def copy_settings(old, new):
    """Copy the settings folder ``old`` to ``new`` (see the module notes).

    Raises OSError (or shutil.Error) when the copy cannot be made; then
    nothing it made is left and no marker is written.
    """
    old, new = Path(old), Path(new)
    if not new.exists():
        staging = new.with_name(f".{new.name}.copying")
        if os.path.lexists(staging):
            shutil.rmtree(staging)  # a copy an earlier start did not finish
        try:
            shutil.copytree(old, staging, symlinks=True)
            _write_marker(staging, old)
            os.rename(staging, new)
        except BaseException:
            shutil.rmtree(staging, ignore_errors=True)
            raise
        return
    made = []
    try:
        for root, dirs, files in os.walk(old):
            rel = Path(root).relative_to(old)
            for name in sorted(dirs):
                source, target = Path(root) / name, new / rel / name
                if source.is_symlink():
                    dirs.remove(name)
                    if not os.path.lexists(target):
                        os.symlink(os.readlink(source), target)
                        made.append(target)
                elif not os.path.lexists(target):
                    target.mkdir()
                    shutil.copystat(source, target)
                    made.append(target)
            for name in sorted(files):
                source, target = Path(root) / name, new / rel / name
                if os.path.lexists(target):
                    continue
                if source.is_symlink():
                    os.symlink(os.readlink(source), target)
                else:
                    shutil.copy2(source, target)
                made.append(target)
        _write_marker(new, old)
    except BaseException:
        for path in reversed(made):
            if path.is_dir() and not path.is_symlink():
                shutil.rmtree(path, ignore_errors=True)
            else:
                try:
                    path.unlink()
                except OSError:
                    pass
        raise


def copy_archive(old, new):
    """Copy the archive ``old`` to ``new`` through SQLite (see the module notes).

    The old file is opened read-only and never written. Raises OSError or
    sqlite3.Error (or ValueError when the copy does not check out); then
    no new archive and no temporary file is left.
    """
    old, new = Path(old), Path(new)
    new.parent.mkdir(parents=True, exist_ok=True)
    tmp = new.with_name(f".{new.name}.copying")
    leftovers = [tmp.with_name(tmp.name + end) for end in ("", "-journal", "-wal", "-shm")]
    for path in leftovers:
        if os.path.lexists(path):
            path.unlink()
    source = target = None
    try:
        source = sqlite3.connect(old.as_uri() + "?mode=ro", uri=True)
        target = sqlite3.connect(str(tmp))
        source.backup(target)
        want = [source.execute(f"PRAGMA {name}").fetchone()[0]
                for name in ("application_id", "user_version")]
        got = [target.execute(f"PRAGMA {name}").fetchone()[0]
               for name in ("application_id", "user_version")]
        check = target.execute("PRAGMA integrity_check").fetchone()[0]
        if check != "ok":
            raise ValueError(f"the copy failed its integrity check ({check})")
        if got != want:
            raise ValueError("the copy does not match the archive it was made from")
        source.close()
        target.close()
        source = target = None
        os.rename(tmp, new)
    except BaseException:
        for connection in (source, target):
            if connection is not None:
                connection.close()
        for path in leftovers:
            try:
                path.unlink()
            except OSError:
                pass
        raise


def _hold_old_folders_lock():
    """Take the shared old-folders lock for the rest of this run."""
    global _held_old_folders_lock
    if _held_old_folders_lock is not None:
        return
    try:
        fd = _open_lock(OLD_FOLDERS_LOCK_NAME)
        fcntl.flock(fd, fcntl.LOCK_SH)
    except OSError:
        return  # best effort: the fallback itself still holds
    _held_old_folders_lock = fd


def _old_folders_in_use():
    """True when another run holds the old-folders lock (it is in fallback)."""
    try:
        fd = _open_lock(OLD_FOLDERS_LOCK_NAME)
    except OSError:
        return False
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        if exc.errno in (errno.EWOULDBLOCK, errno.EAGAIN, errno.EACCES):
            return True
        return False
    finally:
        os.close(fd)  # closing releases the test lock
    return False


def carry_over():
    """Copy the settings and the archive to the new folders, once. NEVER raises.

    Returns the notes the window shows once (an empty list when every part
    was copied now or before, or had nothing to copy). A part that could
    not be copied is used from the old folder for the rest of this run
    (:func:`studio.app_dirs.set_fallback`).
    """
    global _held_old_folders_lock
    app_dirs.set_fallback()
    if _held_old_folders_lock is not None:  # an earlier call in this process
        os.close(_held_old_folders_lock)
        _held_old_folders_lock = None
    parts = []
    if not settings_copied():
        parts.append("settings")
    if not archive_copied():
        parts.append("archive")
    if not parts:
        return []
    failed = {}
    lock = None
    try:
        lock = _open_lock(COPY_LOCK_NAME)
        fcntl.flock(lock, fcntl.LOCK_EX)
    except OSError as exc:
        if lock is not None:
            os.close(lock)
            lock = None
        failed = {part: _reason(exc) for part in parts}
    try:
        if lock is not None:
            busy = _old_folders_in_use()
            if "settings" in parts and not settings_copied():
                try:
                    if busy:
                        raise RuntimeError(STILL_IN_USE_REASON)
                    copy_settings(app_dirs.legacy_config_dir(), app_dirs.new_config_dir())
                except Exception as exc:
                    failed["settings"] = _reason(exc)
            if "archive" in parts and not archive_copied():
                try:
                    if busy:
                        raise RuntimeError(STILL_IN_USE_REASON)
                    copy_archive(app_dirs.legacy_archive_path(), app_dirs.new_archive_path())
                except Exception as exc:
                    failed["archive"] = _reason(exc)
        notes = []
        if failed:
            new_config, new_data = app_dirs.new_config_dir(), app_dirs.data_dir()
            app_dirs.set_fallback(config="settings" in failed, archive="archive" in failed)
            _hold_old_folders_lock()
            if "settings" in failed:
                notes.append(SETTINGS_COPY_FAILED.format(
                    new=app_dirs.display_dir(new_config),
                    reason=failed["settings"],
                    old=app_dirs.display_dir(app_dirs.legacy_config_dir()),
                ))
            if "archive" in failed:
                notes.append(ARCHIVE_COPY_FAILED.format(
                    new=app_dirs.display_dir(new_data),
                    reason=failed["archive"],
                    old=app_dirs.display_dir(app_dirs.legacy_data_dir()),
                ))
        return notes
    except Exception:  # never raises: the app must start, on the old folders
        app_dirs.set_fallback(config="settings" in parts, archive="archive" in parts)
        return []
    finally:
        if lock is not None:
            os.close(lock)  # closing releases the copy lock
