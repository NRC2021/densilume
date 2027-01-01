"""Film profile files: the photographer's own, imported and exported (issue #91).

The format is :mod:`studio.profile_schema`'s; this module adds what needs
the ops (an ``inversion`` profile's settings, turning a profile into
recipe steps and back) and the folder
``~/.config/lumenosity/profiles/`` (:func:`studio.app_dirs.config_dir`),
one ``<id>.json`` per profile.

Using a profile writes explicit values into the recipe, so a finished
edit never depends on a profile file:

- an ``inversion`` profile sets the ``invert`` op and, when it has any,
  the ``curves`` op. Like a preset it adds or replaces, never removes;
- a ``look`` of the photographer's own sets the ``film_look`` op with the
  look's values inside it (its ``look`` param). A look that comes with
  the app is named by its id only, exactly as before issue #91.

An import never replaces a file: a name or id already taken gets a
number. Only saving again under the same name replaces a profile, as with
presets, and raises its version by one.

Every folder function takes the directory first, so tests never touch the
real ``~/.config``. Writes are atomic. Anything malformed raises
``ValueError``; a failing disk raises ``OSError``. No GTK.

Issue: https://github.com/NRC2021/densilume/issues/91

Run from the repo root:

    python3 -m unittest tests.test_profile_files -v
"""

import copy
import json
import os
import re
import unicodedata
from pathlib import Path

from . import app_dirs, filmprofiles
from . import profile_schema as schema
from .ops import curves, film_look, invert

#: The honesty note offered for a profile saved in the app.
DEFAULT_NOTE = "my own settings — not manufacturer data"

_INVERSION_KEYS = ("film", "base_rgb", "density_min", "density_max", "gamma")
_INVERSION_OPTIONAL_KEYS = ("curves",)
_VALUE_KEYS = ("base_rgb", "density_min", "density_max", "gamma")
_NOT_ID = re.compile(r"[^a-z0-9]+")
#: The number :func:`_get_numbered_name` puts behind a name.
_NUMBERED = re.compile(r" \(([1-9][0-9]{0,5})\)$")


def default_profiles_dir() -> Path:
    """``profiles`` in the settings folder: ``~/.config/lumenosity/profiles``."""
    return app_dirs.config_dir() / "profiles"


# --- the whole document ----------------------------------------------------


def _check_inversion_settings(where, settings) -> dict:
    """An inversion's normalised settings (a NEW dict), checked by the ops."""
    schema.check_keys(where, settings, _INVERSION_KEYS, _INVERSION_OPTIONAL_KEYS)
    values = invert.validate(
        {invert.KIND_PARAM: settings["film"], **{key: settings[key] for key in _VALUE_KEYS}}
    )
    checked = {"film": invert.kind_of(values)}
    checked.update({key: values[key] for key in _VALUE_KEYS})
    if "curves" in settings:
        points = curves.validate(settings["curves"])
        if not curves.is_identity(points):
            checked["curves"] = points
    return checked


def check_profile(payload) -> dict:
    """A whole profile, normalised (a NEW dict); ValueError on anything wrong."""
    profile = schema.check_document(payload)
    if profile["kind"] == schema.KIND_LOOK:
        check_settings = schema.check_look_settings
    else:
        check_settings = _check_inversion_settings
    profile["settings"] = check_settings("settings", profile["settings"])
    return profile


def load_profile(path) -> dict:
    """The profile in ``path``; ValueError naming the file when it isn't one."""
    payload = schema.read_json(path)
    try:
        return check_profile(payload)
    except ValueError as exc:
        raise ValueError(f"{Path(path).name} can't be used: {exc}") from exc


def load_shipped_profiles() -> list:
    """Every profile that comes with the app, in file-name order."""
    return [
        load_profile(path)
        for path in sorted(schema.shipped_profiles_dir().glob("*.json"))
    ]


# --- profile <-> recipe ----------------------------------------------------


def get_look_params(profile) -> dict:
    """The ``film_look`` op's params that choose ``profile``, without a strength."""
    if not schema.is_user_id(profile["id"]):
        return {"profile": profile["id"]}
    return {
        "profile": profile["id"],
        film_look.LOOK_PARAM: {
            "name": profile["name"], **copy.deepcopy(profile["settings"])
        },
    }


def get_profile_ops(profile) -> list:
    """The recipe steps using ``profile`` sets, in canonical order."""
    if profile["kind"] == schema.KIND_LOOK:
        return [
            {
                "op": film_look.ID,
                "v": film_look.VERSION,
                **get_look_params(profile),
                "strength": 1.0,
            }
        ]
    settings = copy.deepcopy(profile["settings"])
    params = {key: settings[key] for key in _VALUE_KEYS}
    if settings["film"] != invert.DEFAULT_KIND:
        params[invert.KIND_PARAM] = settings["film"]
    steps = [{"op": invert.ID, "v": invert.VERSION, **params}]
    if "curves" in settings:
        steps.append({"op": curves.ID, "v": curves.VERSION, **settings["curves"]})
    return steps


def _find_op(recipe, op_id):
    return next((op for op in recipe.ops if op["op"] == op_id), None)


def list_savable_kinds(recipe) -> tuple:
    """The kinds ``recipe`` has something to save for, in :data:`KINDS` order."""
    look = _find_op(recipe, film_look.ID)
    available = {
        schema.KIND_LOOK: look is not None and look["strength"] > 0.0,
        schema.KIND_INVERSION: _find_op(recipe, invert.ID) is not None,
    }
    return tuple(kind for kind in schema.KINDS if available[kind])


def _look_settings_of(op) -> dict:
    """The settings that render ``op``'s look at full strength as it is now."""
    own = op.get(film_look.LOOK_PARAM)
    if own is None:
        shipped = filmprofiles.get_profile(op["profile"])
        own = {
            "film": shipped["kind"],
            "base_rgb": list(shipped["base_rgb"]),
            "contrast": shipped["contrast"],
            "warmth": shipped["warmth"],
            "strength": shipped.get("strength", 1.0),
        }
    settings = {key: value for key, value in own.items() if key != "name"}
    settings["strength"] = op["strength"] * settings.get("strength", 1.0)
    return settings


def _settings_from_recipe(recipe, kind) -> dict:
    if kind not in schema.KINDS:
        raise ValueError(f"kind must be one of {', '.join(schema.KINDS)}; got {kind!r}")
    if kind not in list_savable_kinds(recipe):
        if kind == schema.KIND_LOOK:
            raise ValueError("Choose a film profile first, then save it as your own")
        raise ValueError("Turn on Negative conversion first, then save it as a profile")
    if kind == schema.KIND_LOOK:
        return _look_settings_of(_find_op(recipe, film_look.ID))
    op = _find_op(recipe, invert.ID)
    settings = {"film": invert.kind_of(op)}
    settings.update({key: copy.deepcopy(op[key]) for key in _VALUE_KEYS})
    curve_op = _find_op(recipe, curves.ID)
    if curve_op is not None:
        settings["curves"] = {
            name: copy.deepcopy(curve_op[name]) for name in curves.CHANNELS
        }
    return settings


# --- the folder ------------------------------------------------------------


def list_profiles(directory) -> list:
    """The photographer's profiles as ``(path, profile)``, sorted by name.

    A file that is not a readable profile, and one with an id only the
    app's own profiles may have, is left out (importing it says why, and
    gives it an id of its own). A missing folder yields ``[]``.
    """
    directory = Path(directory)
    if not directory.is_dir():
        return []
    entries = []
    for path in directory.glob("*.json"):
        try:
            profile = load_profile(path)
        except ValueError:
            continue
        if schema.is_user_id(profile["id"]):
            entries.append((path, profile))
    return sorted(entries, key=lambda entry: (entry[1]["name"].casefold(), entry[0].name))


def _get_free_id(directory, name, entries) -> str:
    """An unused ``user-…`` id made from ``name``; its file name is free too."""
    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode("ascii")
    slug = _NOT_ID.sub("-", plain.lower()).strip("-")
    if slug.startswith(schema.USER_ID_PREFIX):
        slug = slug[len(schema.USER_ID_PREFIX):]
    base = f"{schema.USER_ID_PREFIX}{slug or 'profile'}"
    taken = {profile["id"] for _path, profile in entries}
    candidate, number = base[: schema.ID_MAX].rstrip("-"), 1
    while candidate in taken or os.path.lexists(directory / f"{candidate}.json"):
        number += 1
        suffix = f"-{number}"
        candidate = base[: schema.ID_MAX - len(suffix)].rstrip("-") + suffix
    return candidate


def _write_profile(path, profile):
    """Write atomically: a new hidden file beside ``path``, then a rename."""
    path = Path(path)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    text = json.dumps(profile, indent=2, ensure_ascii=False) + "\n"
    try:
        with open(temporary, "x", encoding="utf-8") as handle:
            handle.write(text)
        os.replace(temporary, path)
    except FileExistsError:
        raise  # someone else's file: leave it alone
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


def _list_shipped_names() -> set:
    return {schema.get_name_key(profile["name"]) for profile in load_shipped_profiles()}


def _find_entry(entries, name):
    """The ``(path, profile)`` called ``name``, or None; exact spelling first."""
    key = schema.get_name_key(name)
    alike = [entry for entry in entries if schema.get_name_key(entry[1]["name"]) == key]
    exact = [entry for entry in alike if entry[1]["name"] == name]
    return next(iter(exact + alike), None)


def find_replaced_profile(directory, kind, name):
    """The photographer's own profile that saving ``kind`` as ``name`` would replace.

    None when it would replace nothing, also because the save would be
    refused; :func:`save_profile` says why then.
    """
    entry = _find_entry(list_profiles(directory), " ".join(name.split()))
    return entry[1] if entry is not None and entry[1]["kind"] == kind else None


def save_profile(directory, recipe, kind, name, contributor="", note=DEFAULT_NOTE) -> dict:
    """Save what ``recipe`` sets for ``kind`` as the named profile; return it.

    Saving again under the same name (:func:`studio.profile_schema.get_name_key`)
    replaces that profile and raises its version by one; the app asks
    first (:func:`find_replaced_profile`). Refused (``ValueError``): a name one of the app's own
    profiles has, a name the other kind already uses, and a recipe with
    nothing of that kind.
    """
    directory = Path(directory)
    draft = check_profile(
        {
            "schema": schema.SCHEMA,
            "id": f"{schema.USER_ID_PREFIX}draft",
            "name": name,
            "kind": kind,
            "version": 1,
            "contributor": contributor,
            "note": note,
            "settings": _settings_from_recipe(recipe, kind),
        }
    )
    display = draft["name"]
    if schema.get_name_key(display) in _list_shipped_names():
        raise ValueError(f'"{display}" comes with Lumenosity — choose another name')
    entries = list_profiles(directory)
    existing = _find_entry(entries, display)
    if existing is not None:
        path, old = existing
        if old["kind"] != kind:
            raise ValueError(
                f'"{display}" is already the name of another kind of profile — '
                "choose another name"
            )
        draft["id"] = old["id"]
        draft["version"] = old["version"] + 1
    else:
        draft["id"] = _get_free_id(directory, display, entries)
        path = directory / f"{draft['id']}.json"
    directory.mkdir(parents=True, exist_ok=True)
    _write_profile(path, draft)
    return draft


def _get_numbered_name(name, number) -> str:
    """``name`` with ``number`` behind it, shortened when it gets too long."""
    suffix = f" ({number})"
    return name[: schema.NAME_MAX - len(suffix)].rstrip() + suffix


def _get_free_name(name, taken) -> str:
    candidate, number = name, 1
    while schema.get_name_key(candidate) in taken:
        number += 1
        candidate = _get_numbered_name(name, number)
    return candidate


def _is_import_of(known, profile) -> bool:
    """True when ``known`` is ``profile``, perhaps from an earlier import.

    That import gave it an id of its own and, when the name was taken, a
    number behind its name. Everything else must be the same.
    """
    own_keys = ("id", "name")
    if any(known[key] != profile[key] for key in profile if key not in own_keys):
        return False
    if schema.get_name_key(known["name"]) == schema.get_name_key(profile["name"]):
        return True
    numbered = _NUMBERED.search(known["name"])
    return numbered is not None and known["name"] == _get_numbered_name(
        profile["name"], int(numbered[1])
    )


def import_profile(directory, source) -> tuple:
    """Copy the profile file ``source`` into the folder: ``(profile, is_new)``.

    ``is_new`` is False, and nothing is written, when the same profile is
    already there or comes with the app. Otherwise it gets an id of its
    own, and a number behind its name when that name is taken: an import
    never replaces anything. ``source`` is only read.
    """
    directory = Path(directory)
    profile = load_profile(source)
    entries = list_profiles(directory)
    shipped = load_shipped_profiles()
    for known in [entry[1] for entry in entries] + shipped:
        if _is_import_of(known, profile):
            return known, False
    taken = {
        schema.get_name_key(known["name"])
        for known in [entry[1] for entry in entries] + shipped
    }
    profile["name"] = _get_free_name(profile["name"], taken)
    profile["id"] = _get_free_id(directory, profile["name"], entries)
    directory.mkdir(parents=True, exist_ok=True)
    _write_profile(directory / f"{profile['id']}.json", profile)
    return profile, True


def export_profile(profile, target) -> Path:
    """Write ``profile`` to ``target`` (a ``.json`` name) for sharing."""
    target = Path(target)
    if target.suffix.lower() != ".json":
        raise ValueError(f"a profile file's name must end in .json, got {target.name!r}")
    _write_profile(target, check_profile(profile))
    return target


def delete_profile(directory, path) -> bool:
    """Delete one listed file from the folder; False when it was already gone."""
    path = Path(path)
    if path.parent != Path(directory) or path.suffix != ".json":
        raise ValueError(f"{path.name} is not in the profiles folder")
    try:
        path.unlink()
    except FileNotFoundError:
        return False
    return True
