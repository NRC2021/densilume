"""The film profile file format, version 1 (issue #91, PAR-33, backlog FILM-006).

A film profile is one JSON file. The app ships some in
``studio/profiles/``; the photographer's own live in
``~/.config/lumenosity/profiles/`` (:mod:`studio.profile_files`). Every
file is one document::

    {
      "schema": "lumenosity.profile/1",
      "id": "portra-400",
      "name": "Portra 400",
      "kind": "look",
      "version": 1,
      "contributor": "Lumenosity",
      "note": "inspired by stock characteristics — not manufacturer data",
      "settings": { ... }
    }

- ``kind`` is ``"look"`` (a creative look, applied by the ``film_look``
  op) or ``"inversion"`` (a negative conversion and its curves). It
  decides what ``settings`` holds.
- ``version`` is the profile's own version, a whole number from 1.
- ``contributor`` says who made it; it may be empty, never absent.
- ``note`` is the honesty note: where the numbers come from. It is
  mandatory and may not be empty (ADR-0006/0009).
- ``id`` starts with ``user-`` for every profile that did not come with
  the app, and never does for one that did. The two can therefore never
  clash, also not when a later version ships a new profile.

A look's ``settings``: ``film`` (``"color"`` or ``"bw"``), ``base_rgb``
(three whole numbers, 1..255), ``contrast`` (0.5..2), ``warmth`` (-1..1)
and optionally ``strength`` (0..1, default 1): how much of the look a
full-strength use applies, so a look saved at half strength looks the
same when it is chosen again. An inversion's ``settings`` are checked in
:mod:`studio.profile_files`, which may import the ops.

Files saved before the app was renamed (issue #420) carry the old
family, ``<old name>.profile/1`` (:mod:`studio.legacy_names`): they still
load, forever, and come back with the current id, which is the only one
written.

This module holds what the look catalogue and the ``film_look`` op need,
so it imports no op. Anything malformed raises ``ValueError``. Pure
stdlib + :mod:`studio.adjust`.

Issue: https://github.com/NRC2021/densilume/issues/91

Run from the repo root:

    python3 -m unittest tests.test_profile_files -v
"""

import json
import re
import unicodedata
from pathlib import Path

from . import adjust, legacy_names

#: The schema id this build writes, and the family it is of (issue #420).
SCHEMA_FAMILY = "lumenosity.profile/"
SCHEMA_VERSION = 1
SCHEMA = f"{SCHEMA_FAMILY}{SCHEMA_VERSION}"

#: Every family this build reads, best first: the current one, then the
#: one files carried before the rename. The format is the same.
READ_FAMILIES = (SCHEMA_FAMILY, legacy_names.PROFILE_SCHEMA_FAMILY)

KIND_LOOK = "look"
KIND_INVERSION = "inversion"
KINDS = (KIND_LOOK, KIND_INVERSION)

#: What every id of a profile that did not come with the app starts with.
USER_ID_PREFIX = "user-"

#: The film a look is for. A record of what it echoes, not a setting.
LOOK_FILMS = ("color", "bw")

NAME_MAX = 64
CONTRIBUTOR_MAX = 120
NOTE_MAX = 500
ID_MAX = 100
VERSION_MAX = 1_000_000

#: No real profile comes near this; a file above it is not a profile.
FILE_BYTES_MAX = 1_000_000

_DOCUMENT_KEYS = (
    "schema", "id", "name", "kind", "version", "contributor", "note", "settings",
)
_LOOK_KEYS = ("film", "base_rgb", "contrast", "warmth")
_LOOK_OPTIONAL_KEYS = ("strength",)
_ID = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")

#: Characters that draw nothing although Unicode doesn't call them format
#: characters: the Hangul fillers, the grapheme joiner, variation selectors.
_BLANK = frozenset(
    "\u034f\u115f\u1160\u3164\uffa0" + "".join(map(chr, range(0xFE00, 0xFE10)))
)


def shipped_profiles_dir() -> Path:
    """The folder of the profiles that come with the app."""
    return Path(__file__).resolve().parent / "profiles"


def is_user_id(profile_id) -> bool:
    """True for the id of a profile that did not come with the app."""
    return isinstance(profile_id, str) and profile_id.startswith(USER_ID_PREFIX)


def check_keys(where, data, required, optional=()):
    """``data`` when it is an object with exactly these keys; else ValueError."""
    if not isinstance(data, dict):
        raise ValueError(f"{where} must be an object, got {data!r}")
    unknown = sorted(
        str(key) for key in data if key not in required and key not in optional
    )
    if unknown:
        raise ValueError(f"{where} has unknown key(s): {', '.join(unknown)}")
    missing = [key for key in required if key not in data]
    if missing:
        raise ValueError(f"{where} is missing key(s): {', '.join(missing)}")
    return data


def _drop_invisible(text) -> str:
    return "".join(
        character
        for character in text
        if character not in _BLANK and unicodedata.category(character) != "Cf"
    )


def get_name_key(name) -> str:
    """What two profile names are compared by: equal when they look the same.

    Capitals, spaces around and between words, wide or joined letter
    forms and characters that draw nothing make no difference. Such
    characters stay allowed in a name, because emoji and several scripts
    need them; they only can't make a second "Portra 400".
    """
    visible = _drop_invisible(unicodedata.normalize("NFKC", _drop_invisible(name)))
    return " ".join(visible.split()).casefold()


def check_text(where, value, limit, required=True) -> str:
    """One line of text with its spaces tidied, at most ``limit`` characters."""
    if not isinstance(value, str):
        raise ValueError(f"{where} must be a string, got {value!r}")
    text = " ".join(value.split())
    if any(unicodedata.category(character) in ("Cc", "Cs") for character in text):
        raise ValueError(f"{where} must not hold control characters")
    if required and not _drop_invisible(text).strip():
        raise ValueError(f"{where} must not be empty")
    if len(text) > limit:
        raise ValueError(
            f"{where} must be at most {limit} characters, got {len(text)}"
        )
    return text


def check_id(where, value) -> str:
    """A profile id: small letters, digits and single dashes."""
    if (
        not isinstance(value, str)
        or len(value) > ID_MAX
        or not _ID.fullmatch(value)
    ):
        raise ValueError(
            f"{where} must be small letters, digits and single dashes "
            f"(at most {ID_MAX}), got {value!r}"
        )
    return value


def check_look_settings(where, settings) -> dict:
    """A look's normalised settings (a NEW dict); ValueError naming the bad one.

    ``strength`` is kept only when it is not the default 1, so two looks
    that render alike compare equal.
    """
    check_keys(where, settings, _LOOK_KEYS, _LOOK_OPTIONAL_KEYS)
    film = settings["film"]
    if not isinstance(film, str) or film not in LOOK_FILMS:
        raise ValueError(
            f"{where}.film must be one of {', '.join(LOOK_FILMS)}; got {film!r}"
        )
    base = settings["base_rgb"]
    if not isinstance(base, (list, tuple)) or len(base) != 3:
        raise ValueError(f"{where}.base_rgb must be a list of 3 numbers, got {base!r}")
    checked = {
        "film": film,
        "base_rgb": [
            adjust._integer(value, f"{where}.base_rgb", 1, 255) for value in base
        ],
        "contrast": adjust._number(settings["contrast"], f"{where}.contrast", 0.5, 2.0),
        "warmth": adjust._number(settings["warmth"], f"{where}.warmth", -1.0, 1.0),
    }
    strength = adjust._number(
        settings.get("strength", 1.0), f"{where}.strength", 0.0, 1.0
    )
    if strength != 1.0:
        checked["strength"] = strength
    return checked


def check_embedded_look(where, look) -> dict:
    """The look a ``film_look`` op carries: its name plus a look's settings."""
    if not isinstance(look, dict):
        raise ValueError(f"{where} must be an object, got {look!r}")
    if "name" not in look:
        raise ValueError(f"{where} is missing key(s): name")
    settings = {key: value for key, value in look.items() if key != "name"}
    return {
        "name": check_text(f"{where}.name", look["name"], NAME_MAX),
        **check_look_settings(where, settings),
    }


def _check_schema(schema):
    for family in READ_FAMILIES:
        if not (isinstance(schema, str) and schema.startswith(family)):
            continue
        number = schema[len(family):]
        if number == str(SCHEMA_VERSION):
            return
        if number.isascii() and number.isdigit() and int(number[:9]) > SCHEMA_VERSION:
            raise ValueError("it was saved by a newer version of Lumenosity")
    raise ValueError(f"it is not a film profile (its schema is {schema!r})")


def check_document(payload) -> dict:
    """The document without its ``settings`` checked (a NEW dict).

    The kind's own check does the rest: :func:`check_look_settings`, or
    :func:`studio.profile_files.check_profile` for the whole file.
    """
    if not isinstance(payload, dict):
        raise ValueError("it is not a film profile (not a JSON object)")
    _check_schema(payload.get("schema"))
    check_keys("the profile", payload, _DOCUMENT_KEYS)
    kind = payload["kind"]
    if not isinstance(kind, str) or kind not in KINDS:
        raise ValueError(f"kind must be one of {', '.join(KINDS)}; got {kind!r}")
    return {
        "schema": SCHEMA,
        "id": check_id("id", payload["id"]),
        "name": check_text("name", payload["name"], NAME_MAX),
        "kind": kind,
        "version": adjust._integer(payload["version"], "version", 1, VERSION_MAX),
        "contributor": check_text(
            "contributor", payload["contributor"], CONTRIBUTOR_MAX, required=False
        ),
        "note": check_text("note", payload["note"], NOTE_MAX),
        "settings": payload["settings"],
    }


def read_json(path):
    """The parsed JSON in ``path``; ValueError naming the file when it can't be."""
    path = Path(path)
    try:
        if not path.is_file():
            raise ValueError(f"{path.name} is not a file")
        if path.stat().st_size > FILE_BYTES_MAX:
            raise ValueError(f"{path.name} is too big to be a film profile")
        return json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        reason = exc.strerror or str(exc)
        raise ValueError(f"{path.name} could not be read: {reason}") from exc
    except (json.JSONDecodeError, UnicodeDecodeError, RecursionError) as exc:
        raise ValueError(f"{path.name} is not valid JSON") from exc
