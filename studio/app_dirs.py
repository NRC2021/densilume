"""Where Lumenosity keeps its files: the one module that knows the folders (issue #420).

Every part of the app that reads or writes one of its own folders asks
this module, so the folders are named in one place:

- **settings**: ``~/.config/lumenosity/`` (``settings.json``, ``presets/``,
  ``layouts/``), from ``$HOME`` — ``$XDG_CONFIG_HOME`` is not read, as
  before the rename;
- **cache**: ``~/.cache/lumenosity/`` (the preview and Test Scan files),
  from ``$HOME``;
- **data**: ``$XDG_DATA_HOME/lumenosity/`` (``~/.local/share`` by
  default), which holds the archive (``archive.db``); ``install.sh`` puts
  the installed program beside it;
- **converter tools**: ``~/.local/opt/lumenosity/``, then
  ``~/.local/opt/<old name>/``. Tools are looked up path by path, new
  folder first, and new files (Calibration's measured preset, a fresh NegPy
  unpack) go to the new folder. An existing tools folder is never copied
  or moved (River, 2026-12-27; Luz, 2026-12-30).

``<old name>`` is the app's folder name before the rename, from
:mod:`studio.legacy_names`. Every folder is worked out when it is asked
for, from ``$HOME`` and ``$XDG_DATA_HOME`` as they are then, so a test
that points them at a temporary home never reaches the real one.

Stdlib only, no GTK.

Issue: https://github.com/NRC2021/densilume/issues/420
"""

import os
from pathlib import Path

from . import legacy_names

#: The folder name under ``~/.config``, ``~/.cache``, ``~/.local/share``
#: and ``~/.local/opt``.
APP_NAME = "lumenosity"

#: The archive's file name inside the data folder.
ARCHIVE_NAME = "archive.db"


def _data_base():
    return Path(os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share"))


def config_dir():
    """``~/.config/lumenosity``: settings, presets and layouts."""
    return Path.home() / ".config" / APP_NAME


def legacy_config_dir():
    """The settings folder before the rename, ``~/.config/<old name>`` (read only)."""
    return Path.home() / ".config" / legacy_names.APP_NAME


def cache_dir():
    """``~/.cache/lumenosity``: the preview and Test Scan files (disposable)."""
    return Path.home() / ".cache" / APP_NAME


def data_dir():
    """``$XDG_DATA_HOME/lumenosity`` (``~/.local/share/lumenosity`` by default)."""
    return _data_base() / APP_NAME


def legacy_data_dir():
    """The data folder before the rename, ``$XDG_DATA_HOME/<old name>`` (read only)."""
    return _data_base() / legacy_names.APP_NAME


def archive_path():
    """The archive database: ``archive.db`` in :func:`data_dir`."""
    return data_dir() / ARCHIVE_NAME


def legacy_archive_path():
    """The archive database before the rename: ``archive.db`` in :func:`legacy_data_dir`."""
    return legacy_data_dir() / ARCHIVE_NAME


def tools_dir():
    """``~/.local/opt/lumenosity``: where NEW converter-tool files go."""
    return Path.home() / ".local" / "opt" / APP_NAME


def legacy_tools_dir():
    """The tools folder before the rename, ``~/.local/opt/<old name>``, still read."""
    return Path.home() / ".local" / "opt" / legacy_names.APP_NAME


def tools_dirs():
    """The converter-tool folders in the order they are read: new, then old."""
    return (tools_dir(), legacy_tools_dir())


def find_tool(relative):
    """The converter-tool file or folder at ``relative``, new folder first.

    ``<new>/relative`` when it exists, else ``<old>/relative`` when that
    exists, else ``<new>/relative``: where the file would go, so a caller
    that reports a missing tool names the new folder. ``relative`` is a
    path below the tools folder, such as ``"bin/minilab"``.
    """
    relative = Path(relative)
    if relative.is_absolute() or ".." in relative.parts:
        raise ValueError(f"tool path must lie inside the tools folder: {str(relative)!r}")
    for folder in tools_dirs():
        candidate = folder / relative
        if os.path.lexists(candidate):
            return candidate
    return tools_dir() / relative


def darktable_staging_dir():
    """darktable's staging folder in the snap's private home.

    It is the only place under ``$HOME`` that is writable from outside
    the darktable snap and readable inside it (the snap's ``home``
    interface blocks ``/tmp`` and hidden folders such as ``~/.cache``).
    """
    return Path.home() / "snap" / "darktable" / "current" / f"{APP_NAME}-staging"


def display_dir(path):
    """The folder ``path`` as a message shows it: ``~/…`` below the home
    folder, always with a trailing ``/`` (``~/.config/lumenosity/``).

    Messages and tooltips that name one of the app's folders build it with
    this, from the functions above, so the text can never drift from the
    folder the app really uses.
    """
    path = Path(path)
    try:
        text = "~/" + path.relative_to(Path.home()).as_posix()
    except ValueError:
        text = path.as_posix()
    return text if text.endswith("/") else text + "/"
