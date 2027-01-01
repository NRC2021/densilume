"""Every name the app used before it was renamed Lumenosity (issue #420).

River renamed the app on 2026-12-24 and chose a full sweep on 2026-12-27
(ADR-0013): the folders, the settings file beside each picture and the
format ids carry the new name. Files and folders made before the change
must still open, forever, so the old names are kept here, in one place:

- the app **reads** them, always, where it looks for a file;
- the app **never writes** them: every new file gets the new name, and a
  new file shadows an old one at the same place.

Nothing else under ``studio/`` spells the old name in lowercase (a test
checks it, ``tests/test_internal_names.py``); the repository address
``NRC2021/densilume`` is the one exception until the repository itself is
renamed. Stdlib only, no GTK: :mod:`studio.app_dirs` and
:mod:`studio.recipe` read it at import.

Issue: https://github.com/NRC2021/densilume/issues/420
"""

#: The old folder name under ``~/.config``, ``~/.cache``,
#: ``~/.local/share`` and ``~/.local/opt``.
APP_NAME = "densilume"

#: The old application id (GApplication, D-Bus and Wayland app id).
APP_ID = "org.densilume.Studio"

#: The old settings file beside a picture: ``x.tiff`` -> ``x.tiff.densilume.json``.
SIDECAR_SUFFIX = ".densilume.json"

#: The old recipe format id. Read forever, and still the id a recipe's
#: hash is worked out with, so a hash recorded before the rename can always
#: be checked (Luz, 2026-12-30; :func:`studio.recipe.recipe_hash`).
RECIPE_SCHEMA = "densilume.recipe/1"

#: The old preset format id.
PRESET_SCHEMA = "densilume.preset/1"

#: The old film profile format family (issue #91): ``densilume.profile/1``.
PROFILE_SCHEMA_FAMILY = "densilume.profile/"
