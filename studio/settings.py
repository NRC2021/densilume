"""User settings persistence for Lumenosity.

A tiny stdlib-only key/value store (issue #3): settings load at startup
and every change is written back immediately. The file lives at
``~/.config/lumenosity/settings.json`` (:func:`default_settings_path`,
issue #420) and is written atomically
(dump to a sibling temp file, then rename over the target) so a crash
can never leave a half-written file behind.

This module deliberately imports no GTK so it stays unit-testable
headlessly; the UI pages own all widget wiring.
"""

import json
import os
from pathlib import Path

from . import app_dirs

#: The settings file's name inside the settings folder.
SETTINGS_NAME = "settings.json"


def default_settings_path():
    """Where the settings file lives: ``settings.json`` in the settings
    folder (:func:`studio.app_dirs.config_dir`), worked out when asked."""
    return app_dirs.config_dir() / SETTINGS_NAME


#: Every persisted setting and its default. UI pages read and write only
#: keys listed here; unknown keys found in an existing file are preserved.
DEFAULTS = {
    # Directories, so file/dir choosers reopen where the user last was.
    "last_input_dir": None,   # parent of the last picked scan file
    "last_output_dir": None,  # last scan "Save to…" / export destination
    "library_dir": None,      # Library page browse directory
    # Adapter checkbox states per page (name -> bool).
    "adapters": {},           # Convert page
    "queue_adapters": {},     # Queue page
    # Scan page preferences.
    "resolution_index": 0,    # 0..3 -> 400/800/1600/3200 dpi
    "source_index": 0,       # 0 = Flatbed, 1 = Transparency Unit
    "depth_index": 0,         # index into depth.available_depths() (issue #35)
    "preview_quality": "detailed",  # "detailed" | "fast" (issue #46)
    # Per-exposure multi-pass defaults (issue #35/46).
    "multiexposure_enabled": False,  # scan a 2nd brightness-shifted pass
    "multiexposure_offset": -40,     # extra-pass brightness offset (-100..100)
    # Export page preferences.
    "jpeg_quality": 95,       # contact sheet JPEG quality (1..100)
    "contact_sheet": True,    # generate a contact sheet on export
    "export_profile": "srgb",  # ICC profile choice (issue #4)
    "custom_profile_path": None,  # ICC file for the "custom" choice
    # Named batches (issue #105): the batch-name field and the
    # per-batch output counter (name -> last reserved index). The
    # counter is persisted so numbering continues across app sessions.
    "batch_name": "",         # batch-name field (sanitised at use time)
    "batch_counters": {},     # batch name -> last reserved index
    # Edit/Queue page seams (issue #75).
    "guide_dismissed": False,  # the one-time guide was dismissed for good
    "queue_mode": "convert",   # queue pane mode: convert | preset | scan
    # Adjustments panel mode (issue #87): "beginner" shows the essential
    # controls only, "expert" every control with numeric entry. Expert by
    # default, so an existing panel keeps every control it showed before.
    "adjust_mode": "expert",
}


def _coerce(default, value):
    """``(ok, value)``: whether a loaded ``value`` fits ``default``'s type.

    ``None`` defaults hold an optional path or name: ``None`` or a
    string. Booleans must be booleans; whole numbers accept an int or a
    float with no fraction (``95.0`` -> ``95``), never a bool; strings
    and dicts must be exactly that (issue #207).
    """
    if default is None:
        return (value is None or isinstance(value, str)), value
    if isinstance(default, bool):
        return isinstance(value, bool), value
    if isinstance(default, int):
        if isinstance(value, bool):
            return False, value
        if isinstance(value, int):
            return True, value
        if isinstance(value, float) and value.is_integer():
            return True, int(value)
        return False, value
    if isinstance(default, float):
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return True, float(value)
        return False, value
    return isinstance(value, type(default)), value


class Settings:
    """Persistent settings backed by a JSON file.

    Loads in the constructor; ``set``/``update`` write through to disk
    immediately (save-on-change). A missing or corrupt file falls back
    to ``DEFAULTS`` without raising — settings must never keep the app
    from starting.
    """

    def __init__(self, path=None):
        self.path = Path(path) if path else default_settings_path()
        self._data = {}
        self._listeners = []
        self.load()

    # -- persistence ---------------------------------------------------------

    def load(self):
        """(Re)load from disk. Missing/corrupt files yield the defaults.

        A known key whose stored value has the wrong type for its
        default (``"jpeg_quality": "high"``) is dropped and the default
        used, so a hand-edited or foreign file can never keep the app
        from starting (issue #207). Unknown keys are kept as they are.
        """
        data = {
            key: (dict(value) if isinstance(value, dict) else value)
            for key, value in DEFAULTS.items()
        }
        try:
            parsed = json.loads(self.path.read_text())
            if isinstance(parsed, dict):
                for key, value in parsed.items():
                    if key not in DEFAULTS:
                        data[key] = value
                        continue
                    ok, value = _coerce(DEFAULTS[key], value)
                    if ok:
                        data[key] = value
        except (OSError, ValueError):
            pass
        self._data = data
        return self

    def save(self):
        """Write the settings file atomically (temp file + rename)."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        tmp.write_text(json.dumps(self._data, indent=2) + "\n")
        os.replace(tmp, self.path)
        return str(self.path)

    # -- access --------------------------------------------------------------

    def get(self, key, default=None):
        """Fetch a setting; falls back to the default, then ``default``."""
        value = self._data.get(key, DEFAULTS.get(key))
        return default if value is None else value

    def set(self, key, value, save=True):
        """Store a setting and (by default) write it to disk immediately."""
        self._data[key] = value
        if save:
            self.save()
        self._notify((key,))
        return value

    def update(self, mapping):
        """Store several settings at once with a single disk write."""
        self._data.update(mapping)
        self.save()
        self._notify(tuple(mapping))

    # -- change notification --------------------------------------------------

    def listen(self, callback):
        """Register ``callback(key, value)`` for every later change.

        The callback runs after the value is stored and saved, once per
        changed key (``set``) or once per key of an ``update``). It is how
        two views of one setting — the Preview window's and the Edit
        pane's Beginner/Expert mode (issue #87) — stay in step: the mode
        is ONE setting, so whichever panel writes it, the other hears it
        here. :meth:`load` never notifies.

        Returns ``callback``, so registering can be written inline.
        Listener errors are swallowed: a view must never be able to keep
        a setting from being saved.
        """
        if callback not in self._listeners:
            self._listeners.append(callback)
        return callback

    def unlisten(self, callback):
        """Drop a listener :meth:`listen` registered (no error when absent)."""
        try:
            self._listeners.remove(callback)
        except ValueError:
            pass

    def _notify(self, keys):
        for callback in list(self._listeners):
            for key in keys:
                try:
                    callback(key, self._data.get(key))
                except Exception:
                    pass

    def reserve_batch_index(self, name) -> int:
        """Reserve the next output index for the named batch (issue #105).

        Thin persistence wrapper around the single counter-advance
        implementation (``studio.export.reserve_batch_index``): the
        counter advances by one, is stored under ``batch_counters``
        and saved immediately, so numbering continues across scans and
        across app sessions within the same batch name. Raises
        ``ValueError`` on genuinely bad parameters.
        """
        from .export import reserve_batch_index as advance

        counters = dict(self.get("batch_counters") or {})
        index = advance(counters, name)
        self.set("batch_counters", counters)
        return index

    def as_dict(self):
        """A plain copy of everything currently stored."""
        return dict(self._data)
