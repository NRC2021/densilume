"""The project, roll and frame store (issue #114, backlog ARCH-001/ARCH-002).

An index of the scans on disk: which project and roll each frame belongs
to, where the file is, its SHA-256, what is known about its capture, and
what was decided about it (a star rating, a colour label, tags). The light
table (#115) and duplicate detection (#117) read it.

The store **points at files; it never owns, moves or writes them.** Every
file is only ever opened for reading (to hash it and read its image
header). The sidecar beside a capture stays the record of its settings
(ADR-0011, decision D3); the store keeps only that recipe's hash.

Stdlib ``sqlite3`` only: no GTK, no third-party package. PIL is used only
to read an image's header for its capture details.

Schema
------
The schema version is SQLite's ``PRAGMA user_version``; ``PRAGMA
application_id`` marks the file as a Lumenosity archive, so a database
some other program wrote is never touched. :func:`open_archive` runs every
missing migration, each in ONE transaction that also sets the new version,
so a migration either completes or leaves the file exactly as it was.
Migrations only add tables, columns and indexes: no row is ever deleted or
rewritten by one.

Version 1, the index (ARCH-001):

- ``projects``: ``id``, ``name`` (unique), ``created_at``.
- ``rolls``: one per ingested folder. ``id``, ``project_id`` (a project,
  or NULL when the roll is in none), ``name``, ``folder`` (the absolute
  folder path, unique), ``created_at``.
- ``frames``: one per image file. ``id``, ``roll_id``, ``path`` (absolute,
  unique), ``size`` and ``mtime_ns`` (as last seen), ``sha256`` (the
  checksum recorded when the frame was first indexed), ``capture_time``
  (see "Capture time" below), ``device``, ``scan_settings`` (JSON),
  ``recipe_hash`` (of the sidecar beside it, NULL when there is none or
  it cannot be read), ``added_at``.

Version 2, decisions and verification (ARCH-002):

- ``frames`` gains ``status`` (``ok``, ``changed`` or ``missing``: what the
  last check found on disk; existing rows become ``ok``) and
  ``verified_at`` (when a check last recorded the status: an ingest that
  hashed the file, every whole-roll check, and a single-frame check whose
  status changed; NULL for existing rows, which were never checked).
- ``ratings``: at most one per frame. ``frame_id`` (the key), ``stars``
  (0–5), ``label`` (a colour from :data:`LABELS`, or NULL), ``updated_at``.
- ``tags``: ``id``, ``name`` (unique, case-insensitive). ``frame_tags``:
  ``frame_id`` + ``tag_id`` (the key).
- Indexes on ``frames.sha256`` (exact duplicates, #117) and
  ``frame_tags.tag_id``.

Version 3, folded rolls (#335):

- ``folded_rolls``: one row per roll retired by :meth:`ArchiveDB.fold_roll`.
  ``id``, ``roll_id`` (the retired roll's id when it was folded; its row
  is gone from ``rolls``, and SQLite may give the id to a later roll),
  ``into_roll_id`` (the roll it was folded into; not a
  foreign key, so a roll that took over others can itself be folded),
  ``folded_at``, and ``record``: JSON holding the retired roll's row,
  every one of its frames' rows with their rating and tags, the folder the
  surviving roll left, and the values the surviving roll's won over. No
  rating, label or tag is ever lost without a trace.
- An index on ``folded_rolls.into_roll_id``.

A frame's recorded ``sha256`` is never replaced on its own: a file whose
bytes changed is marked ``changed`` and reported, and only
:meth:`ArchiveDB.accept_current_checksum` (a deliberate decision) records
the new checksum. A file that disappeared is marked ``missing``; its row,
rating and tags stay.

Every public method raises ``ValueError`` on bad parameters.
:class:`ArchiveVersionError` (a ``ValueError``) means the database was
written by a newer Lumenosity; it is opened for nothing and left as it is.
:class:`ArchiveDatabaseError` (a ``ValueError`` too) means SQLite itself
failed: a damaged, read-only or locked archive, or a full disk. A write
that fails is rolled back completely.

Locking
-------
A write takes SQLite's write lock only for its inserts and updates. Files
are hashed and read before it is taken, so while one connection ingests a
large roll, others can read, rate, tag and verify. Checking a single frame
writes only when its status changed; :meth:`ArchiveDB.verify_roll` writes
the whole roll's results in one transaction.

Capture time (#314)
-------------------
A frame's ``capture_time`` is when its scan happened, taken from the first
of these that holds one: the scan time (``captured_at``) in the frame's
metadata record (#116, ``<scan>.lumenosity.meta.json``, found as
:func:`metadata.load_for` finds it); the file's EXIF DateTimeDigitized;
its TIFF DateTime tag (306). scanimage writes neither tag, so for a real
scan the record is the only source. Every time is stored in one form:
ISO 8601 in UTC, whole seconds (``2026-12-01T09:30:00+00:00``), like every
other time in the store. An EXIF time is read in the zone its EXIF 2.31
offset tag gives (OffsetTimeDigitized, or OffsetTime for tag 306); one
with no offset is read as UTC, as :func:`metadata.read_embedded` reads
it. A frame with none of the three has no capture time (NULL).

Each ingest refreshes it, as it does ``recipe_hash``: for a frame whose
bytes are unchanged, a time one of the three gives replaces the recorded
one. When none gives a time, the recorded time stays: the bytes are the
same scan, and a time given to :meth:`ArchiveDB.record_capture` is kept.
A frame whose bytes changed keeps its recorded time until
:meth:`ArchiveDB.accept_current_checksum` and the next ingest. The record
and the image are only read.

Re-linking (#316)
-----------------
A roll IS its folder, so a renamed or moved folder ingests as a new roll.
:meth:`ArchiveDB.relink_roll` tells the store instead that an existing roll
now lives in another folder: frames are matched by file name and checked
against their recorded checksums, and the roll keeps its id, name and
project while its frames keep their ids, ratings, labels and tags. It
needs no schema change: only ``rolls.folder`` and ``frames.path`` (with
the status columns) are rewritten, in one transaction.

Folding (#335)
--------------
If the renamed folder was ingested before the old roll was re-linked, it
is already a second, accidental roll, and the re-link is refused (one roll
per folder). :meth:`ArchiveDB.fold_roll` folds that accidental roll into
the original: the original takes over the folder and the accidental roll's
frames, keeps its id, name, project and frames, and wins wherever both
hold a rating or label for the same frame (or a project); values only the
accidental roll holds are kept, and tags are combined. The accidental roll is
retired: its row and the records of the frames it shared with the
original leave the index, and ``folded_rolls`` keeps all of it. Only the
index changes; files are only read.

Issues: https://github.com/NRC2021/densilume/issues/114,
https://github.com/NRC2021/densilume/issues/314,
https://github.com/NRC2021/densilume/issues/316 and
https://github.com/NRC2021/densilume/issues/335

Run its tests from the repo root:

    python3 -m unittest tests.test_archive_db tests.test_archive_capture_time tests.test_archive_relink tests.test_archive_fold -v
"""

import functools
import hashlib
import json
import os
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

from PIL import Image

from .depth import usable_dpi

#: ``PRAGMA application_id`` of a Lumenosity archive ("DSLM").
APPLICATION_ID = 0x44534C4D

#: Image files a folder ingest indexes (the Library's own list).
IMAGE_EXTENSIONS = (".tiff", ".tif", ".ppm", ".jpg", ".jpeg", ".png")

#: Colour labels a frame can carry (or none).
LABELS = ("red", "yellow", "green", "blue", "purple")

#: A frame's ``status``: what the last look at the file found.
STATUSES = ("ok", "changed", "missing")

_HASH_CHUNK = 1 << 20

#: Where an image's capture time is read from (#314): the Exif directory's
#: DateTimeDigitized and the main directory's DateTime, each with the EXIF
#: 2.31 tag that gives its offset from UTC.
_EXIF_IFD = 0x8769
_TAG_DATETIME = 306
_TAG_DATETIME_DIGITIZED = 0x9004
_TAG_OFFSET_TIME = 0x9010  # OffsetTime: the zone of DateTime (306)
_TAG_OFFSET_TIME_DIGITIZED = 0x9012
_EXIF_OFFSET = re.compile(r"^([+-])(\d{2}):(\d{2})$")


class ArchiveVersionError(ValueError):
    """The database was written by a newer Lumenosity (its schema version is
    above :data:`SCHEMA_VERSION`). It is left untouched."""


class ArchiveDatabaseError(ValueError):
    """SQLite itself failed: the archive is damaged, read-only, locked by
    another writer for longer than the wait, or the disk is full. The
    ``sqlite3`` error is chained as ``__cause__``. A write that failed was
    rolled back completely."""


def _database_errors(method):
    """Re-raise any ``sqlite3.Error`` from ``method`` as ArchiveDatabaseError."""
    @functools.wraps(method)
    def wrapper(*args, **kwargs):
        try:
            return method(*args, **kwargs)
        except sqlite3.Error as exc:
            raise ArchiveDatabaseError(f"archive database error: {exc}") from exc
    return wrapper


def _rollback(conn):
    """ROLLBACK if a transaction is still open. SQLite ends a transaction
    on its own after some errors (a full disk, for one); a second ROLLBACK
    then would replace the real error with "no transaction is active"."""
    if conn.in_transaction:
        conn.execute("ROLLBACK")


def default_path():
    """``$XDG_DATA_HOME/densilume/archive.db`` (``~/.local/share`` by default)."""
    base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(base) / "densilume" / "archive.db"


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def file_sha256(path):
    """SHA-256 hex digest of ``path``'s bytes, read in chunks. Raises OSError."""
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(_HASH_CHUNK), b""):
            digest.update(chunk)
    return digest.hexdigest()


# --- schema ---------------------------------------------------------------

#: Migration N takes the schema from version N-1 to N. Each is a list of
#: statements run in one transaction. Never edit a released migration: add
#: the next one. They may only add (tables, columns, indexes); a migration
#: that would drop or rewrite rows does not belong here.
MIGRATIONS = {
    1: (
        f"PRAGMA application_id = {APPLICATION_ID}",
        """CREATE TABLE projects (
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL UNIQUE,
            created_at TEXT NOT NULL
        )""",
        """CREATE TABLE rolls (
            id INTEGER PRIMARY KEY,
            project_id INTEGER REFERENCES projects(id) ON DELETE RESTRICT,
            name TEXT NOT NULL,
            folder TEXT NOT NULL UNIQUE,
            created_at TEXT NOT NULL
        )""",
        """CREATE TABLE frames (
            id INTEGER PRIMARY KEY,
            roll_id INTEGER NOT NULL REFERENCES rolls(id) ON DELETE RESTRICT,
            path TEXT NOT NULL UNIQUE,
            size INTEGER NOT NULL,
            mtime_ns INTEGER NOT NULL,
            sha256 TEXT NOT NULL,
            capture_time TEXT,
            device TEXT,
            scan_settings TEXT,
            recipe_hash TEXT,
            added_at TEXT NOT NULL
        )""",
        "CREATE INDEX frames_roll ON frames(roll_id)",
    ),
    2: (
        "ALTER TABLE frames ADD COLUMN status TEXT NOT NULL DEFAULT 'ok' "
        "CHECK (status IN ('ok', 'changed', 'missing'))",
        "ALTER TABLE frames ADD COLUMN verified_at TEXT",
        """CREATE TABLE ratings (
            frame_id INTEGER PRIMARY KEY REFERENCES frames(id) ON DELETE RESTRICT,
            stars INTEGER NOT NULL DEFAULT 0 CHECK (stars BETWEEN 0 AND 5),
            label TEXT,
            updated_at TEXT NOT NULL
        )""",
        """CREATE TABLE tags (
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL UNIQUE COLLATE NOCASE
        )""",
        """CREATE TABLE frame_tags (
            frame_id INTEGER NOT NULL REFERENCES frames(id) ON DELETE RESTRICT,
            tag_id INTEGER NOT NULL REFERENCES tags(id) ON DELETE RESTRICT,
            PRIMARY KEY (frame_id, tag_id)
        )""",
        "CREATE INDEX frames_sha256 ON frames(sha256)",
        "CREATE INDEX frame_tags_tag ON frame_tags(tag_id)",
    ),
    3: (
        """CREATE TABLE folded_rolls (
            id INTEGER PRIMARY KEY,
            roll_id INTEGER NOT NULL,
            into_roll_id INTEGER NOT NULL,
            folded_at TEXT NOT NULL,
            record TEXT NOT NULL
        )""",
        "CREATE INDEX folded_rolls_into ON folded_rolls(into_roll_id)",
    ),
}

#: The schema version this build writes.
SCHEMA_VERSION = max(MIGRATIONS)


def _schema_version(conn):
    return conn.execute("PRAGMA user_version").fetchone()[0]


def _check_ours(conn, path):
    """Raise ValueError unless ``conn`` is empty or a Lumenosity archive."""
    app_id = conn.execute("PRAGMA application_id").fetchone()[0]
    version = _schema_version(conn)
    if app_id == APPLICATION_ID:
        if version > SCHEMA_VERSION:
            raise ArchiveVersionError(
                f"{path} was written by a newer version of Lumenosity "
                f"(archive version {version}; this version reads up to "
                f"{SCHEMA_VERSION})"
            )
        return
    tables = conn.execute(
        "SELECT count(*) FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'"
    ).fetchone()[0]
    if app_id != 0 or version != 0 or tables:
        raise ValueError(f"{path} is not a Lumenosity archive database")


def migrate(conn, migrations=None):
    """Bring ``conn`` up to the newest version in ``migrations``.

    Each missing migration runs in its own transaction together with the
    ``user_version`` bump, so a failure rolls that migration back
    completely and re-raises: the file stays at the last version that
    completed, with every row it had. The version is read inside that
    transaction, so connections migrating at once take turns. Returns the
    version reached.
    """
    migrations = MIGRATIONS if migrations is None else migrations
    target = max(migrations)
    while True:
        # The version is read only once the write lock is held, so two
        # connections opening a new archive at once never both run the
        # same migration: the second waits, then finds it done.
        conn.execute("BEGIN IMMEDIATE")
        try:
            version = _schema_version(conn)
            if version >= target:
                conn.execute("COMMIT")
                return version
            step = version + 1
            for statement in migrations[step]:
                conn.execute(statement)
            conn.execute(f"PRAGMA user_version = {int(step)}")
            conn.execute("COMMIT")
        except BaseException:
            _rollback(conn)
            raise


def open_archive(path=None, migrations=None):
    """Open (creating if needed) the archive at ``path`` and migrate it.

    ``path`` defaults to :func:`default_path`. Raises
    :class:`ArchiveVersionError` for an archive from a newer Lumenosity
    and ``ValueError`` for a file that is not a Lumenosity archive; neither
    is written to. :class:`ArchiveDatabaseError` means SQLite failed (a
    failed migration is rolled back first).
    """
    target = Path(default_path() if path is None else path)
    if target.exists() and not target.is_file():
        raise ValueError(f"archive path is not a file: {target}")
    if path is None:
        target.parent.mkdir(parents=True, exist_ok=True)
    try:
        conn = sqlite3.connect(str(target), isolation_level=None)
    except sqlite3.Error as exc:
        raise ValueError(f"cannot open archive {target}: {exc}") from None
    try:
        try:
            _check_ours(conn, target)
        except sqlite3.DatabaseError as exc:
            raise ValueError(f"{target} is not a Lumenosity archive database ({exc})") from None
        conn.execute("PRAGMA foreign_keys = ON")
        migrate(conn, migrations)
    except sqlite3.Error as exc:
        conn.close()
        raise ArchiveDatabaseError(f"cannot open archive {target}: {exc}") from exc
    except BaseException:
        conn.close()
        raise
    conn.row_factory = sqlite3.Row
    return ArchiveDB(conn, target)


# --- reading a file -------------------------------------------------------

def _unchanged(frame, stat):
    """True when ``frame`` is recorded as ``ok`` with ``stat``'s size and
    modification time: its file need not be hashed again."""
    return (
        frame is not None
        and frame["status"] == "ok"
        and frame["size"] == stat.st_size
        and frame["mtime_ns"] == stat.st_mtime_ns
    )


def _look_at(path, frame):
    """What an ingest needs from ``path`` on disk, read with no lock held:
    ``{"stat", "sha", "details", "capture_time", "recipe_hash"}``, or None
    when the file cannot be read. ``sha`` is None when ``frame`` (its
    record, or None) shows the file unchanged; ``details`` is None unless
    there is no record yet. ``capture_time`` is read every time (#314).
    The file is only read."""
    try:
        stat = os.stat(path)
        sha = None if _unchanged(frame, stat) else file_sha256(path)
    except OSError:
        return None
    details = _image_details(path) if frame is None else None
    return {
        "stat": stat,
        "sha": sha,
        "details": details,
        "capture_time": _capture_time(path, details),
        "recipe_hash": _recipe_hash(path),
    }


def _check_file(frame):
    """Hash ``frame``'s file (a row or dict with ``id``, ``path`` and
    ``sha256``) and say what was found: :meth:`ArchiveDB.verify_frame`'s
    report. Reads only; touches no database."""
    try:
        actual = file_sha256(frame["path"])
    except OSError:
        actual = None
    if actual is None:
        status = "missing"
    else:
        status = "ok" if actual == frame["sha256"] else "changed"
    return {
        "frame_id": frame["id"],
        "path": frame["path"],
        "status": status,
        "expected": frame["sha256"],
        "actual": actual,
    }


def _image_details(path):
    """``(capture_time, device, scan_settings)`` from the image header.

    Only what the file itself says: the capture time its EXIF holds
    (:func:`_exif_capture_time`), Make and Model, and the pixel size, mode
    and resolution. Anything absent is None, and an unreadable image gives
    all None. A damaged resolution tag (0/0 or 1/0, issue #385) leaves out
    only the resolution. The file is only read.
    """
    try:
        with Image.open(path) as image:
            exif = image.getexif()
            when = _exif_capture_time(exif)
            settings = {"size": list(image.size), "mode": image.mode}
            dpi = usable_dpi(image.info.get("dpi"))
            if dpi:
                settings["dpi"] = [round(v, 3) for v in dpi[:2]]
    except Exception:
        return None, None, None
    device = " ".join(str(exif.get(tag)).strip() for tag in (271, 272) if exif.get(tag))
    return when, device or None, json.dumps(settings, sort_keys=True)


def _utc_text(moment):
    """``moment`` (a datetime with a zone) as the store's one form for a
    time: ISO 8601 in UTC, whole seconds. Raises ValueError or
    OverflowError for a moment UTC cannot hold."""
    return moment.astimezone(timezone.utc).isoformat(timespec="seconds")


def _exif_text(value):
    """An EXIF ASCII value as text up to its first NUL, or None."""
    if isinstance(value, bytes):
        value = value.decode("ascii", "replace")
    if not isinstance(value, str):
        return None
    return value.split("\x00", 1)[0].strip()


def _exif_zone(offset):
    """An EXIF 2.31 offset tag's value (``+01:00``) as a timezone; UTC when
    there is none or it is not an offset."""
    match = _EXIF_OFFSET.match(_exif_text(offset) or "")
    if match is None:
        return timezone.utc
    sign, hours, minutes = match.group(1), int(match.group(2)), int(match.group(3))
    if hours > 23 or minutes > 59:
        return timezone.utc
    delta = timedelta(hours=hours, minutes=minutes)
    return timezone(-delta if sign == "-" else delta)


def _exif_time(value, offset):
    """An EXIF date and time (``2026:12:01 09:30:00``) in the zone of
    ``offset`` (an EXIF 2.31 offset tag's value, or None: UTC), as the
    store's one form. None when ``value`` is not a full date and time."""
    from . import metadata

    text = _exif_text(value)
    if not text:
        return None
    try:
        normal = metadata.parse_date(text)
        if len(normal) != len("2026-12-01T09:30:00"):
            return None  # a date with no time of day is not a capture time
        moment = datetime.strptime(normal, "%Y-%m-%dT%H:%M:%S")
        return _utc_text(moment.replace(tzinfo=_exif_zone(offset)))
    except (ValueError, OverflowError):
        return None


def _exif_capture_time(exif):
    """The capture time an image's EXIF (a PIL ``Image.Exif``, read while
    the image is open) holds, as the store's one form: DateTimeDigitized,
    else the TIFF DateTime tag (306); None when neither holds a date and
    time (#314). Never raises."""
    try:
        sub = exif.get_ifd(_EXIF_IFD)
    except Exception:
        sub = {}
    try:
        return _exif_time(
            sub.get(_TAG_DATETIME_DIGITIZED), sub.get(_TAG_OFFSET_TIME_DIGITIZED)
        ) or _exif_time(exif.get(_TAG_DATETIME), sub.get(_TAG_OFFSET_TIME))
    except Exception:
        return None


def _record_capture_time(path):
    """The scan time in ``path``'s metadata record (#116), as the store's
    one form; None when there is no readable record or it holds no scan
    time. The record is only read."""
    from . import metadata

    loaded = metadata.load_for(str(path))
    captured_at = loaded["record"].captured_at if loaded["status"] == "loaded" else None
    if not captured_at:
        return None
    try:
        return _utc_text(datetime.fromisoformat(captured_at))
    except (ValueError, OverflowError):
        return None


def _capture_time(path, details=None):
    """When the scan that made ``path`` happened (#314), as the store's one
    form, or None: the scan time in its metadata record, else the time its
    EXIF holds (:func:`_exif_capture_time`). ``details`` is
    :func:`_image_details`'s result when it was already read, so the image
    is not opened twice. Files are only read."""
    when = _record_capture_time(path)
    if when is not None:
        return when
    if details is not None:
        return details[0]
    try:
        with Image.open(path) as image:
            return _exif_capture_time(image.getexif())
    except Exception:
        return None


def _recipe_hash(path):
    """The hash of the recipe in ``path``'s sidecar, or None."""
    from . import recipe

    loaded = recipe.load_sidecar(str(path))
    return loaded["hash"] if loaded["status"] == "loaded" else None


def _resolve_folder(folder):
    if not isinstance(folder, (str, os.PathLike)) or not str(folder):
        raise ValueError(f"folder must be a path, got {folder!r}")
    resolved = Path(folder).expanduser().resolve()
    if not resolved.is_dir():
        raise ValueError(f"not a folder: {resolved}")
    return resolved


def _image_files(resolved):
    """The image files directly in folder ``resolved``, sorted. Raises
    ValueError when the folder cannot be listed."""
    try:
        return sorted(
            entry for entry in resolved.iterdir()
            if entry.suffix.lower() in IMAGE_EXTENSIONS and entry.is_file()
        )
    except OSError as exc:
        raise ValueError(f"cannot read folder {resolved}: {exc}") from None


def _look_for_relink(path):
    """What a re-link needs from ``path``, read with no lock held:
    ``{"stat", "sha", "recipe_hash"}``, or None when the file cannot be
    read. The file is only read."""
    try:
        stat = os.stat(path)
        sha = file_sha256(path)
    except OSError:
        return None
    return {"stat": stat, "sha": sha, "recipe_hash": _recipe_hash(path)}


def _still_as_looked(present, looks):
    """True when every file :func:`_look_for_relink` read (``looks``, by
    name; paths in ``present``) still has the size and modification time
    it was read with. A file that could not be read is not checked."""
    for name, look in looks.items():
        if look is None:
            continue
        try:
            stat = os.stat(present[name])
        except OSError:
            return False
        if (stat.st_size, stat.st_mtime_ns) != (look["stat"].st_size, look["stat"].st_mtime_ns):
            return False
    return True


def _check_name(kind, name):
    if not isinstance(name, str) or not name.strip():
        raise ValueError(f"{kind} name must be a non-empty string, got {name!r}")
    return name.strip()


def _check_id(kind, value):
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{kind} id must be an int >= 1, got {value!r}")
    return value


# --- the store ------------------------------------------------------------

class ArchiveDB:
    """One open archive. Use :func:`open_archive`; close with :meth:`close`
    (or a ``with`` block). One thread per instance, as for ``sqlite3``."""

    def __init__(self, conn, path):
        self._conn = conn
        self.path = Path(path)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def close(self):
        self._conn.close()

    @property
    def schema_version(self):
        return _schema_version(self._conn)

    @contextmanager
    def _transaction(self):
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            yield self._conn
            self._conn.execute("COMMIT")
        except BaseException:
            _rollback(self._conn)
            raise

    # projects and rolls

    def add_project(self, name):
        """The id of the project called ``name``, creating it if needed."""
        name = _check_name("project", name)
        with self._transaction() as conn:
            row = conn.execute("SELECT id FROM projects WHERE name = ?", (name,)).fetchone()
            if row is not None:
                return row["id"]
            return conn.execute(
                "INSERT INTO projects (name, created_at) VALUES (?, ?)", (name, _now())
            ).lastrowid

    def projects(self):
        return [dict(row) for row in self._conn.execute("SELECT * FROM projects ORDER BY name")]

    def rolls(self, project_id=None):
        """Every roll, or only those in ``project_id``, by name."""
        if project_id is None:
            rows = self._conn.execute("SELECT * FROM rolls ORDER BY name, id")
        else:
            rows = self._conn.execute(
                "SELECT * FROM rolls WHERE project_id = ? ORDER BY name, id",
                (_check_id("project", project_id),),
            )
        return [dict(row) for row in rows]

    def set_roll_project(self, roll_id, project_id):
        """Put roll ``roll_id`` in project ``project_id`` (None: in no project)."""
        _check_id("roll", roll_id)
        if project_id is not None:
            self._require("projects", _check_id("project", project_id))
        with self._transaction() as conn:
            self._require("rolls", roll_id)
            conn.execute("UPDATE rolls SET project_id = ? WHERE id = ?", (project_id, roll_id))

    # frames

    def frames(self, roll_id=None):
        """Every frame (or one roll's), by path, without touching the files."""
        if roll_id is None:
            rows = self._conn.execute("SELECT * FROM frames ORDER BY path")
        else:
            rows = self._conn.execute(
                "SELECT * FROM frames WHERE roll_id = ? ORDER BY path",
                (_check_id("roll", roll_id),),
            )
        return [dict(row) for row in rows]

    def frames_with_sha256(self, sha256):
        """Frames whose recorded checksum is ``sha256`` (exact copies)."""
        if not isinstance(sha256, str):
            raise ValueError(f"sha256 must be a string, got {sha256!r}")
        rows = self._conn.execute(
            "SELECT * FROM frames WHERE sha256 = ? ORDER BY path", (sha256.lower(),)
        )
        return [dict(row) for row in rows]

    def frame(self, frame_id, verify=True):
        """Frame ``frame_id`` as a dict, its checksum verified first.

        With ``verify`` (the default) the file is hashed and compared with
        the recorded checksum (ARCH-002): the dict's ``status`` is what was
        found, and ``verification`` holds :meth:`verify_frame`'s report.
        """
        _check_id("frame", frame_id)
        report = self.verify_frame(frame_id) if verify else None
        row = self._conn.execute("SELECT * FROM frames WHERE id = ?", (frame_id,)).fetchone()
        if row is None:
            raise ValueError(f"no frame with id {frame_id}")
        result = dict(row)
        if report is not None:
            result["verification"] = report
        return result

    def verify_frame(self, frame_id):
        """Hash frame ``frame_id``'s file and compare it with the record.

        Returns ``{"frame_id", "path", "status", "expected", "actual"}``:
        ``status`` is ``"ok"``, ``"changed"`` (the bytes differ from the
        recorded checksum; ``actual`` is the new one) or ``"missing"``
        (no file, or it cannot be read; ``actual`` is None). The file is
        hashed with no lock held, and the frame is written only when its
        ``status`` changes (with ``verified_at``); its recorded ``sha256``
        is never replaced. The file is only read.
        """
        _check_id("frame", frame_id)
        row = self._conn.execute(
            "SELECT id, path, sha256, status FROM frames WHERE id = ?", (frame_id,)
        ).fetchone()
        if row is None:
            raise ValueError(f"no frame with id {frame_id}")
        report = _check_file(row)
        if report["status"] != row["status"]:
            with self._transaction() as conn:
                conn.execute(
                    "UPDATE frames SET status = ?, verified_at = ? WHERE id = ?",
                    (report["status"], _now(), frame_id),
                )
        return report

    def verify_roll(self, roll_id):
        """Check every frame in ``roll_id``, as :meth:`verify_frame` does;
        the reports, in path order.

        A deliberate whole-roll check: every file is hashed first, with no
        lock held, then ONE transaction records each frame's ``status`` and
        sets ``verified_at`` on all of them.
        """
        reports = [_check_file(frame) for frame in self.frames(roll_id)]
        if reports:
            when = _now()
            with self._transaction() as conn:
                conn.executemany(
                    "UPDATE frames SET status = ?, verified_at = ? WHERE id = ?",
                    [(report["status"], when, report["frame_id"]) for report in reports],
                )
        return reports

    def accept_current_checksum(self, frame_id):
        """Record the file's CURRENT checksum for ``frame_id``: a deliberate
        decision that its changed bytes are the ones to keep. Returns the
        new checksum. Raises ValueError when the file cannot be read."""
        _check_id("frame", frame_id)
        row = self._conn.execute("SELECT path FROM frames WHERE id = ?", (frame_id,)).fetchone()
        if row is None:
            raise ValueError(f"no frame with id {frame_id}")
        try:
            stat = os.stat(row["path"])
            actual = file_sha256(row["path"])
        except OSError as exc:
            raise ValueError(f"cannot read {row['path']}: {exc}") from None
        with self._transaction() as conn:
            conn.execute(
                "UPDATE frames SET sha256 = ?, size = ?, mtime_ns = ?, status = 'ok', "
                "verified_at = ? WHERE id = ?",
                (actual, stat.st_size, stat.st_mtime_ns, _now(), frame_id),
            )
        return actual

    def record_capture(self, frame_id, capture_time=None, device=None, scan_settings=None):
        """Record capture details the file itself does not carry (for example
        from the scan that made it). Only the arguments given are written;
        ``scan_settings`` is a dict, stored as JSON. At the next ingest, a
        capture time the frame's metadata record, EXIF DateTimeDigitized or
        TIFF DateTime gives replaces ``capture_time`` (#314); when none
        gives one, it stays."""
        _check_id("frame", frame_id)
        updates = {}
        for column, value in (("capture_time", capture_time), ("device", device)):
            if value is not None:
                if not isinstance(value, str):
                    raise ValueError(f"{column} must be a string, got {value!r}")
                updates[column] = value
        if scan_settings is not None:
            if not isinstance(scan_settings, dict):
                raise ValueError(f"scan_settings must be a dict, got {scan_settings!r}")
            try:
                updates["scan_settings"] = json.dumps(scan_settings, sort_keys=True)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"scan_settings must be JSON-ready: {exc}") from None
        if not updates:
            return
        assignments = ", ".join(f"{column} = ?" for column in updates)
        with self._transaction() as conn:
            self._require("frames", frame_id)
            conn.execute(
                f"UPDATE frames SET {assignments} WHERE id = ?",
                (*updates.values(), frame_id),
            )

    # ingest

    def ingest_folder(self, folder, project=None, roll_name=None):
        """Index the image files directly in ``folder`` as one roll.

        Idempotent: ingesting the same folder again, with nothing changed
        on disk, changes nothing in the store. A file already indexed is
        re-hashed only when its size or modification time changed; if its
        bytes differ from the recorded checksum it is marked ``changed``
        and reported, never re-recorded. A file indexed before and now gone
        is marked ``missing``; its row stays. A frame's ``recipe_hash``
        follows its sidecar, which may have been saved since, and its
        ``capture_time`` follows its metadata record, EXIF DateTimeDigitized
        and TIFF DateTime, in that order (#314; see the module's "Capture
        time"). Files are only read.

        ``project`` (a name) puts a NEW roll in that project, creating it
        if needed; ``roll_name`` names a new roll (default: the folder's
        name). An existing roll keeps its name and project.

        A roll IS its folder (one roll per folder). A folder that was
        renamed or moved is ingested as a NEW roll, without the old roll's
        ratings, labels and tags; the old roll's frames read ``missing``
        once they are verified. :meth:`relink_roll` instead moves the old
        roll, with its ratings, labels and tags, to the new folder (#316);
        once the new folder has been ingested, :meth:`fold_roll` folds the
        new roll back into the old one (#335).

        Returns ``{"roll_id", "added", "unchanged", "changed", "missing",
        "unreadable"}``: ``unchanged`` is a count, the others are lists of
        paths. ``unreadable`` lists files that could not be read and were
        not indexed.
        """
        resolved = _resolve_folder(folder)
        if roll_name is not None:
            roll_name = _check_name("roll", roll_name)
        if project is not None:
            project = _check_name("project", project)

        files = _image_files(resolved)
        report = {
            "roll_id": None, "added": [], "unchanged": 0,
            "changed": [], "missing": [], "unreadable": [],
        }
        # First every file is read (hashed, its header and sidecar read)
        # with NO lock held, so other connections can read, rate and
        # verify while a large roll is hashed. Only the writes below take
        # the lock, for as long as the inserts and updates take.
        row = self._conn.execute(
            "SELECT id FROM rolls WHERE folder = ?", (str(resolved),)
        ).fetchone()
        known = self._known_frames(row["id"]) if row is not None else {}
        looks = {str(entry): _look_at(str(entry), known.get(str(entry))) for entry in files}

        with self._transaction() as conn:
            row = conn.execute("SELECT id FROM rolls WHERE folder = ?", (str(resolved),)).fetchone()
            if row is None:
                project_id = None
                if project is not None:
                    conn.execute(
                        "INSERT OR IGNORE INTO projects (name, created_at) VALUES (?, ?)",
                        (project, _now()),
                    )
                    project_id = conn.execute(
                        "SELECT id FROM projects WHERE name = ?", (project,)
                    ).fetchone()["id"]
                roll_id = conn.execute(
                    "INSERT INTO rolls (project_id, name, folder, created_at) VALUES (?, ?, ?, ?)",
                    (project_id, roll_name or resolved.name, str(resolved), _now()),
                ).lastrowid
            else:
                roll_id = row["id"]
            report["roll_id"] = roll_id
            # Read again under the lock: another connection may have
            # ingested this folder since the files were looked at.
            known = self._known_frames(roll_id)
            for entry in files:
                # The file's own path in this folder: a symlink is indexed
                # where it is, so it can never collide with another roll.
                path = str(entry)
                self._ingest_file(conn, roll_id, path, known.get(path), looks[path], report)
            for path, frame in known.items():
                if path not in looks and not os.path.isfile(path):
                    report["missing"].append(path)
                    if frame["status"] != "missing":
                        conn.execute(
                            "UPDATE frames SET status = 'missing' WHERE id = ?", (frame["id"],)
                        )
        return report

    def _known_frames(self, roll_id):
        return {
            row["path"]: row
            for row in self._conn.execute("SELECT * FROM frames WHERE roll_id = ?", (roll_id,))
        }

    def _ingest_file(self, conn, roll_id, path, frame, look, report):
        """Record what :func:`_look_at` found for ``path``. Runs under the
        write lock; it reads a file only if the record changed since the
        look (another connection ingested the folder meanwhile)."""
        if look is None:
            report["unreadable"].append(path)
            return
        stat = look["stat"]
        if _unchanged(frame, stat):
            self._refresh_recipe_hash(conn, frame, look["recipe_hash"])
            self._refresh_capture_time(conn, frame, look["capture_time"])
            report["unchanged"] += 1
            return
        sha = look["sha"]
        if sha is None:
            try:
                sha = file_sha256(path)
            except OSError:
                report["unreadable"].append(path)
                return
        if frame is None:
            _, device, settings = look["details"] or _image_details(path)
            now = _now()
            conn.execute(
                "INSERT INTO frames (roll_id, path, size, mtime_ns, sha256, capture_time, "
                "device, scan_settings, recipe_hash, added_at, verified_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (roll_id, path, stat.st_size, stat.st_mtime_ns, sha, look["capture_time"],
                 device, settings, look["recipe_hash"], now, now),
            )
            report["added"].append(path)
            return
        if sha == frame["sha256"]:
            # Same bytes (touched, or back after going missing).
            conn.execute(
                "UPDATE frames SET size = ?, mtime_ns = ?, status = 'ok', verified_at = ? "
                "WHERE id = ?",
                (stat.st_size, stat.st_mtime_ns, _now(), frame["id"]),
            )
            self._refresh_recipe_hash(conn, frame, look["recipe_hash"])
            self._refresh_capture_time(conn, frame, look["capture_time"])
            report["unchanged"] += 1
            return
        report["changed"].append(path)
        if frame["status"] != "changed":
            conn.execute(
                "UPDATE frames SET status = 'changed', verified_at = ? WHERE id = ?",
                (_now(), frame["id"]),
            )

    @staticmethod
    def _refresh_recipe_hash(conn, frame, current):
        """Follow the sidecar: it is the record of the settings (ADR-0011)."""
        if current != frame["recipe_hash"]:
            conn.execute(
                "UPDATE frames SET recipe_hash = ? WHERE id = ?", (current, frame["id"])
            )

    @staticmethod
    def _refresh_capture_time(conn, frame, current):
        """Follow the metadata record, EXIF and TIFF DateTime (#314): a time
        one of them gives (``current``) replaces the recorded one. None
        (none gives one) keeps the recorded time: the bytes are unchanged,
        so it is the same scan."""
        if current is not None and current != frame["capture_time"]:
            conn.execute(
                "UPDATE frames SET capture_time = ? WHERE id = ?", (current, frame["id"])
            )

    # re-linking a renamed or moved folder (#316)

    def relink_roll(self, roll_id, folder):
        """Tell the store that roll ``roll_id`` now lives in ``folder``.

        For a roll whose folder was renamed or moved. The roll keeps its
        id, name and project, and its frames keep their ids, so every
        frame's stars, colour label and tags stay with it. Nothing is
        added, deleted or merged, and files are only read.

        Each frame is matched by its file name in ``folder``, and the file
        is hashed and compared with the frame's recorded checksum:

        - same bytes: the frame points at the new file, ``ok``;
        - different bytes: it points at the new file and is marked
          ``changed``; its recorded ``sha256`` is kept (only
          :meth:`accept_current_checksum` replaces it);
        - no file of that name: it points where the roll now expects it
          (``folder``/its name) and is marked ``missing``, so an ingest
          finds it if the file comes back; its row, rating and tags stay;
        - a file of that name that cannot be read: as missing, but
          reported as ``unreadable``.

        A file is matched by name only: a file renamed during the move is
        not matched by its checksum, and reads as one missing frame plus
        one new file. Image files in ``folder`` that the roll never had are
        reported as ``new`` and NOT added; :meth:`ingest_folder` on the
        folder adds them to this roll. Every frame's ``verified_at`` is
        set, as a whole-roll check sets it.

        Refused with ValueError, writing nothing: a folder that is already
        a roll (this one or another: one roll per folder), and a folder
        holding none of the roll's file names (most likely the wrong
        folder). Files are hashed with no lock held; then ONE transaction
        moves the roll and all its frames, or nothing at all. Re-linking
        back to the old folder undoes it.

        Returns ``{"roll_id", "folder", "old_folder", "ok", "changed",
        "missing", "unreadable", "new"}``: the folders as strings, the
        rest lists of the frames' (or new files') paths in ``folder``.
        """
        _check_id("roll", roll_id)
        resolved = _resolve_folder(folder)
        # Fail fast, before any file is hashed; checked again under the lock.
        self._relink_target(roll_id, resolved)
        files = _image_files(resolved)
        present = {entry.name: str(entry) for entry in files}
        names = {Path(frame["path"]).name for frame in self.frames(roll_id)}
        looks = {name: _look_for_relink(present[name]) for name in sorted(names & set(present))}

        with self._transaction() as conn:
            old_folder = self._relink_target(roll_id, resolved)
            frames = sorted(self._known_frames(roll_id).values(), key=lambda f: f["path"])
            by_name = {Path(frame["path"]).name: frame for frame in frames}
            if by_name and not set(by_name) & set(present):
                raise ValueError(
                    f"{resolved} holds none of the files of roll {roll_id} "
                    f"(in {old_folder}); not re-linked"
                )
            for name in by_name:
                path = str(resolved / name)
                clash = conn.execute(
                    "SELECT roll_id FROM frames WHERE path = ? AND roll_id != ?", (path, roll_id)
                ).fetchone()
                if clash is not None:
                    raise ValueError(f"{path} is already a frame of roll {clash['roll_id']}")

            report = {
                "roll_id": roll_id, "folder": str(resolved), "old_folder": old_folder,
                "ok": [], "changed": [], "missing": [], "unreadable": [],
                "new": sorted(path for name, path in present.items() if name not in by_name),
            }
            conn.execute("UPDATE rolls SET folder = ? WHERE id = ?", (str(resolved), roll_id))
            self._repoint_frames(conn, by_name, resolved, present, looks, report)
        return report

    @staticmethod
    def _repoint_frames(conn, by_name, resolved, present, looks, report):
        """Point each frame of ``by_name`` (file name -> row) at its name in
        folder ``resolved``, recording what its file there holds, and add
        its new path to ``report``'s ``ok``, ``changed``, ``missing`` or
        ``unreadable``. ``present`` maps the image file names found in the
        folder to their paths and ``looks`` what :func:`_look_for_relink`
        read from them with no lock held. Runs under the write lock; the
        recorded ``sha256`` is never replaced."""
        when = _now()
        for name, frame in by_name.items():
            path = str(resolved / name)
            if name not in present:
                report["missing"].append(path)
                status = "missing"
            else:
                # A frame recorded since the look (another connection
                # ingested meanwhile) is read now, under the lock.
                look = looks[name] if name in looks else _look_for_relink(path)
                if look is None:
                    report["unreadable"].append(path)
                    status = "missing"
                elif look["sha"] == frame["sha256"]:
                    report["ok"].append(path)
                    conn.execute(
                        "UPDATE frames SET path = ?, size = ?, mtime_ns = ?, status = 'ok', "
                        "recipe_hash = ?, verified_at = ? WHERE id = ?",
                        (path, look["stat"].st_size, look["stat"].st_mtime_ns,
                         look["recipe_hash"], when, frame["id"]),
                    )
                    continue
                else:
                    report["changed"].append(path)
                    status = "changed"
            conn.execute(
                "UPDATE frames SET path = ?, status = ?, verified_at = ? WHERE id = ?",
                (path, status, when, frame["id"]),
            )

    def _relink_target(self, roll_id, resolved):
        """Roll ``roll_id``'s current folder; ValueError when there is no such
        roll or ``resolved`` is already a roll's folder."""
        roll = self._conn.execute("SELECT folder FROM rolls WHERE id = ?", (roll_id,)).fetchone()
        if roll is None:
            raise ValueError(f"no roll with id {roll_id}")
        owner = self._conn.execute(
            "SELECT id FROM rolls WHERE folder = ?", (str(resolved),)
        ).fetchone()
        if owner is not None:
            if owner["id"] == roll_id:
                raise ValueError(f"{resolved} is already the folder of roll {roll_id}")
            raise ValueError(
                f"{resolved} is already the folder of roll {owner['id']} (one roll per folder)"
            )
        return roll["folder"]

    # folding an accidentally created roll into the roll it came from (#335)

    def fold_roll(self, roll_id, into_roll_id):
        """Fold roll ``roll_id`` into roll ``into_roll_id`` and retire it.

        For a renamed or moved folder that was ingested as a new roll
        (``roll_id``, the accidental one) before the roll it came from
        (``into_roll_id``, the original) was re-linked to it. The original
        takes over the accidental roll's folder and frames and keeps its
        own id, name, project and frames, with their ids, so their stars,
        colour labels and tags stay with them. Only the index changes:
        files are only read, never written, moved or deleted.

        Frames are matched by file name only, as :meth:`relink_roll`
        matches them (a checksum match could pair the wrong frame where a
        roll holds two identical files). For each file name both rolls
        hold, the original's frame stays and the accidental roll's record
        of it is retired, after its decisions are folded in:

        - stars: the original's, unless it has none (0 stars), then the
          accidental roll's;
        - colour label: the original's, unless it has none, then the
          accidental roll's;
        - tags: both rolls' tags, combined.

        Where both hold stars or a label and they differ, the original's
        is kept and the pair is reported under ``conflicts``. The roll's
        project follows the same rule: an original in no project takes the
        accidental roll's; two different projects keep the original's, and
        that is reported as a conflict too. The original keeps its name. A frame only
        the accidental roll has moves to the original roll as it is, with
        its id, file record and decisions. Each of the original's frames
        is then pointed at its name in the folder and checked against its
        recorded checksum, exactly as :meth:`relink_roll` does: ``ok``,
        ``changed`` (recorded ``sha256`` kept; only
        :meth:`accept_current_checksum` replaces it), ``missing`` (row,
        rating and tags kept) or ``unreadable``.

        The accidental roll is retired: its row and the records of the
        frames it shared with the original leave the index, and a
        ``folded_rolls`` row keeps everything they held, including every
        value the original's won over (:meth:`folded_rolls`).

        Refused with ValueError, writing nothing: bad ids, a roll that
        does not exist, a roll folded into itself, an accidental roll whose
        folder is no longer a folder on disk (the original could not take
        it over; most likely the two rolls were given the wrong way round),
        and two rolls that share no frame file name (their frames don't
        match; a roll with no frames matches none). Files are hashed with
        no lock held; then ONE transaction makes every change, or none. If
        the accidental roll changed while its files were being hashed (it
        was re-linked to another folder, an image file came or went in its
        folder, or a hashed file's size or modification time changed), the
        fold is refused with ValueError, writing nothing: call it again.

        Returns ``{"roll_id", "folded_roll_id", "folder", "old_folder",
        "merged", "moved", "ok", "changed", "missing", "unreadable",
        "conflicts"}``: ``folder`` is the folder the original now has and
        ``old_folder`` the one it had; ``merged`` lists the paths of the
        frames both rolls held, ``moved`` those only the accidental roll
        held; ``ok``, ``changed``, ``missing`` and ``unreadable`` list the
        original's frames by their new paths, as :meth:`relink_roll`
        reports them; ``conflicts`` lists ``{"frame_id", "path", "field",
        "kept", "dropped"}``, ``field`` being ``"stars"`` or ``"label"``
        (or ``"project"``, with ``frame_id`` None, ``path`` the folder and
        the two project ids).
        """
        _check_id("roll", roll_id)
        _check_id("roll", into_roll_id)
        if roll_id == into_roll_id:
            raise ValueError(f"cannot fold roll {roll_id} into itself")
        # Fail fast, before any file is hashed; checked again under the lock.
        hashed_folder = self._fold_pair(roll_id, into_roll_id)["folder"]
        files = _image_files(hashed_folder)
        present = {entry.name: str(entry) for entry in files}
        names = {Path(frame["path"]).name for frame in self.frames(into_roll_id)}
        looks = {name: _look_for_relink(present[name]) for name in sorted(names & set(present))}

        with self._transaction() as conn:
            pair = self._fold_pair(roll_id, into_roll_id)
            folder, ours, theirs = pair["folder"], pair["ours"], pair["theirs"]
            # What was read with no lock held must still be what is there:
            # the same folder, the same image files, each file read with
            # the size and modification time it had. Otherwise another
            # connection or program changed the roll meanwhile.
            if (
                folder != hashed_folder
                or _image_files(folder) != files
                or not _still_as_looked(present, looks)
            ):
                raise ValueError(
                    f"roll {roll_id} changed while its files were being checked; "
                    "nothing was folded, try again"
                )
            for name in ours:
                path = str(folder / name)
                clash = conn.execute(
                    "SELECT roll_id FROM frames WHERE path = ? AND roll_id NOT IN (?, ?)",
                    (path, roll_id, into_roll_id),
                ).fetchone()
                if clash is not None:
                    raise ValueError(f"{path} is already a frame of roll {clash['roll_id']}")

            report = {
                "roll_id": into_roll_id, "folded_roll_id": roll_id,
                "folder": str(folder), "old_folder": pair["into"]["folder"],
                "merged": [], "moved": [], "ok": [], "changed": [], "missing": [],
                "unreadable": [], "conflicts": [],
            }
            record = {
                "roll": dict(pair["folded"]), "old_folder": pair["into"]["folder"],
                "frames": [], "conflicts": report["conflicts"],
            }
            for name in sorted(theirs):
                frame = theirs[name]
                kept = dict(frame)
                rating = conn.execute(
                    "SELECT stars, label, updated_at FROM ratings WHERE frame_id = ?",
                    (frame["id"],),
                ).fetchone()
                kept["rating"] = dict(rating) if rating is not None else None
                kept["tags"] = self.tags(frame["id"])
                if name in ours:
                    target = ours[name]
                    path = str(folder / name)
                    self._fold_decisions(conn, frame["id"], target["id"], path, report)
                    conn.execute("DELETE FROM frame_tags WHERE frame_id = ?", (frame["id"],))
                    conn.execute("DELETE FROM ratings WHERE frame_id = ?", (frame["id"],))
                    conn.execute("DELETE FROM frames WHERE id = ?", (frame["id"],))
                    kept["outcome"], kept["into_frame_id"] = "merged", target["id"]
                    report["merged"].append(path)
                else:
                    conn.execute(
                        "UPDATE frames SET roll_id = ? WHERE id = ?", (into_roll_id, frame["id"])
                    )
                    kept["outcome"], kept["into_frame_id"] = "moved", frame["id"]
                    report["moved"].append(frame["path"])
                record["frames"].append(kept)
            project_id = pair["into"]["project_id"]
            other_project = pair["folded"]["project_id"]
            if project_id is None:
                project_id = other_project
            elif other_project not in (None, project_id):
                report["conflicts"].append({
                    "frame_id": None, "path": str(folder), "field": "project",
                    "kept": project_id, "dropped": other_project,
                })
            conn.execute("DELETE FROM rolls WHERE id = ?", (roll_id,))
            conn.execute(
                "UPDATE rolls SET folder = ?, project_id = ? WHERE id = ?",
                (str(folder), project_id, into_roll_id),
            )
            self._repoint_frames(
                conn, {name: ours[name] for name in sorted(ours)}, folder, present, looks, report
            )
            conn.execute(
                "INSERT INTO folded_rolls (roll_id, into_roll_id, folded_at, record) "
                "VALUES (?, ?, ?, ?)",
                (roll_id, into_roll_id, _now(), json.dumps(record, sort_keys=True)),
            )
        return report

    def _fold_pair(self, roll_id, into_roll_id):
        """What :meth:`fold_roll` needs to know about its two rolls:
        ``{"folded", "into"}`` (their rows), ``{"theirs", "ours"}`` (their
        frames by file name) and ``folder`` (the folded roll's folder, a
        Path). ValueError when the fold is refused."""
        rolls = {}
        for key, row_id in (("folded", roll_id), ("into", into_roll_id)):
            row = self._conn.execute("SELECT * FROM rolls WHERE id = ?", (row_id,)).fetchone()
            if row is None:
                raise ValueError(f"no roll with id {row_id}")
            rolls[key] = row
        folder = Path(rolls["folded"]["folder"])
        if not folder.is_dir():
            raise ValueError(
                f"the folder of roll {roll_id} is no longer a folder: {folder}; roll "
                f"{into_roll_id} cannot take it over (are the two rolls the wrong way round?)"
            )
        frames = {}
        for key, row_id in (("theirs", roll_id), ("ours", into_roll_id)):
            rows = self._known_frames(row_id).values()
            frames[key] = {Path(frame["path"]).name: frame for frame in rows}
            if len(frames[key]) != len(rows):
                raise ValueError(f"roll {row_id} holds two frames of the same file name")
        if not set(frames["theirs"]) & set(frames["ours"]):
            raise ValueError(
                f"rolls {roll_id} and {into_roll_id} share no frame file name; "
                f"their frames don't match, so roll {roll_id} was not folded"
            )
        return {**rolls, **frames, "folder": folder}

    def _fold_decisions(self, conn, from_id, to_id, path, report):
        """Fold frame ``from_id``'s stars, label and tags into frame
        ``to_id`` (at ``path``): ``to_id``'s own values win, values only
        ``from_id`` holds are kept, and every value that lost is added to
        ``report["conflicts"]``. Runs under the write lock."""
        theirs = conn.execute(
            "SELECT stars, label, updated_at FROM ratings WHERE frame_id = ?", (from_id,)
        ).fetchone()
        if theirs is not None:
            ours = conn.execute(
                "SELECT stars, label FROM ratings WHERE frame_id = ?", (to_id,)
            ).fetchone()
            if ours is None:
                conn.execute(
                    "INSERT INTO ratings (frame_id, stars, label, updated_at) VALUES (?, ?, ?, ?)",
                    (to_id, theirs["stars"], theirs["label"], theirs["updated_at"]),
                )
            else:
                merged = {}
                for field, empty in (("stars", 0), ("label", None)):
                    kept, other = ours[field], theirs[field]
                    if kept == empty:
                        kept = other
                    elif other not in (empty, kept):
                        report["conflicts"].append({
                            "frame_id": to_id, "path": path, "field": field,
                            "kept": kept, "dropped": other,
                        })
                    merged[field] = kept
                if (merged["stars"], merged["label"]) != (ours["stars"], ours["label"]):
                    conn.execute(
                        "UPDATE ratings SET stars = ?, label = ?, updated_at = ? WHERE frame_id = ?",
                        (merged["stars"], merged["label"], _now(), to_id),
                    )
        conn.execute(
            "INSERT OR IGNORE INTO frame_tags (frame_id, tag_id) "
            "SELECT ?, tag_id FROM frame_tags WHERE frame_id = ?",
            (to_id, from_id),
        )

    def folded_rolls(self, roll_id=None):
        """Every roll retired by :meth:`fold_roll` (or only those folded
        into roll ``roll_id``), oldest first: ``{"id", "roll_id",
        "into_roll_id", "folded_at", "record"}``, ``record`` decoded (the
        retired roll's row, its frames' rows with ``rating``, ``tags``,
        ``outcome`` (``"merged"`` or ``"moved"``) and ``into_frame_id``,
        ``old_folder`` and ``conflicts``)."""
        if roll_id is None:
            rows = self._conn.execute("SELECT * FROM folded_rolls ORDER BY id")
        else:
            rows = self._conn.execute(
                "SELECT * FROM folded_rolls WHERE into_roll_id = ? ORDER BY id",
                (_check_id("roll", roll_id),),
            )
        return [{**dict(row), "record": json.loads(row["record"])} for row in rows]

    # decisions: ratings, labels, tags

    def set_rating(self, frame_id, stars):
        """Give frame ``frame_id`` 0–5 stars."""
        _check_id("frame", frame_id)
        if isinstance(stars, bool) or not isinstance(stars, int) or not 0 <= stars <= 5:
            raise ValueError(f"stars must be an int 0-5, got {stars!r}")
        self._upsert_rating(frame_id, "stars", stars)

    def set_label(self, frame_id, label):
        """Give frame ``frame_id`` a colour label from :data:`LABELS`, or None."""
        _check_id("frame", frame_id)
        if label is not None and label not in LABELS:
            raise ValueError(f"label must be None or one of {', '.join(LABELS)}; got {label!r}")
        self._upsert_rating(frame_id, "label", label)

    def _upsert_rating(self, frame_id, column, value):
        with self._transaction() as conn:
            self._require("frames", frame_id)
            conn.execute(
                f"INSERT INTO ratings (frame_id, {column}, updated_at) VALUES (?, ?, ?) "
                f"ON CONFLICT(frame_id) DO UPDATE SET {column} = excluded.{column}, "
                "updated_at = excluded.updated_at",
                (frame_id, value, _now()),
            )

    def rating(self, frame_id):
        """``{"stars", "label"}`` for frame ``frame_id`` (0 stars, no label if unset)."""
        _check_id("frame", frame_id)
        row = self._conn.execute(
            "SELECT stars, label FROM ratings WHERE frame_id = ?", (frame_id,)
        ).fetchone()
        return {"stars": row["stars"], "label": row["label"]} if row else {"stars": 0, "label": None}

    def add_tag(self, frame_id, name):
        """Tag frame ``frame_id`` with ``name`` (tags match case-insensitively)."""
        _check_id("frame", frame_id)
        name = _check_name("tag", name)
        with self._transaction() as conn:
            self._require("frames", frame_id)
            conn.execute("INSERT OR IGNORE INTO tags (name) VALUES (?)", (name,))
            tag_id = conn.execute("SELECT id FROM tags WHERE name = ?", (name,)).fetchone()["id"]
            conn.execute(
                "INSERT OR IGNORE INTO frame_tags (frame_id, tag_id) VALUES (?, ?)",
                (frame_id, tag_id),
            )

    def remove_tag(self, frame_id, name):
        """Take tag ``name`` off frame ``frame_id`` (the tag itself stays)."""
        _check_id("frame", frame_id)
        name = _check_name("tag", name)
        with self._transaction() as conn:
            conn.execute(
                "DELETE FROM frame_tags WHERE frame_id = ? AND tag_id = "
                "(SELECT id FROM tags WHERE name = ?)",
                (frame_id, name),
            )

    def tags(self, frame_id):
        """Frame ``frame_id``'s tag names, sorted."""
        _check_id("frame", frame_id)
        rows = self._conn.execute(
            "SELECT tags.name FROM frame_tags JOIN tags ON tags.id = frame_tags.tag_id "
            "WHERE frame_tags.frame_id = ? ORDER BY tags.name COLLATE NOCASE",
            (frame_id,),
        )
        return [row["name"] for row in rows]

    def _require(self, table, row_id):
        if self._conn.execute(f"SELECT 1 FROM {table} WHERE id = ?", (row_id,)).fetchone() is None:
            raise ValueError(f"no {table[:-1]} with id {row_id}")


# Every public ArchiveDB method keeps the ValueError contract for SQLite
# failures too (a damaged, read-only or locked archive, a full disk).
for _name, _value in list(vars(ArchiveDB).items()):
    if _name.startswith("_"):
        continue
    if isinstance(_value, property):
        setattr(ArchiveDB, _name, property(_database_errors(_value.fget)))
    elif callable(_value):
        setattr(ArchiveDB, _name, _database_errors(_value))
del _name, _value
