"""Non-destructive edit recipe, schema v1 (issue #71, PAR-01).

A recipe describes how to render one source image: an ordered list of
versioned edit ops (``studio/ops``) plus output settings. It is plain
JSON, so it can live in a sidecar beside the capture (ADR-0011,
decision 2; sidecars are written by :func:`save_sidecar` and read by
:func:`load_sidecar`, issue #74). The original image
is never written: :func:`save` refuses any path that is not ``.json``.

JSON shape::

    {
      "schema": "lumenosity.recipe/1",
      "source": {"path": "...", "sha256": "<64 hex>", "size": [w, h],
                 "kind": "unknown" | "positive" | "negative-color" | "negative-bw"},
      "ops": [{"op": "levels", "v": 1, "black": 10, "mid": 1.4, "white": 240}],
      "output": {"depth": "8", "icc": null, "size": null},
      "app": "optional free text (the app that wrote it)"
    }

``source`` may be null: an exposure's recipe exists before its capture
does. ``output.depth`` uses ``studio.depth.OUTPUT_DEPTHS``; ``output.icc``
is null or a ``studio.icc.NAMED_PROFILES`` key. Nothing applies the
output block yet.

Recipes written before the app was renamed Lumenosity (issue #420) carry
the old format id and sit beside the capture under the old sidecar name
(both in :mod:`studio.legacy_names`): they are still read, forever, and
never written.

Validation is strict, and every failure raises ValueError: an unknown
schema, an unknown key at any level, an unknown or reserved op, an op
version this build does not have, an out-of-range param, or ops out of
the canonical order (``studio.ops.CANONICAL_ORDER``).

Issue: https://github.com/NRC2021/densilume/issues/71
Issue: https://github.com/NRC2021/densilume/issues/74
"""

import copy
import hashlib
import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image

from . import adjust, depth, icc, legacy_names
from . import ops as oplib

#: The schema id this module writes (issue #420).
SCHEMA = "lumenosity.recipe/1"

#: Every schema id this module reads: the current one, then the one
#: recipes carried before the rename. The format is the same.
READ_SCHEMAS = (SCHEMA, legacy_names.RECIPE_SCHEMA)

#: The schema id :func:`recipe_hash` works the hash out with, whichever id
#: the file carries: the one recipes had before the rename, so a hash that
#: finished pictures and manifests recorded then still matches (Luz,
#: 2026-12-30). Never change it.
HASH_SCHEMA = legacy_names.RECIPE_SCHEMA

#: What the source image holds.
SOURCE_KINDS = ("unknown", "positive", "negative-color", "negative-bw")

#: The Scan page's Film Type -> the source kind a capture records
#: (issue #92). The scanner offers only these two, so a black-and-white
#: negative is picked by hand in the negative conversion tool.
FILM_TYPE_KINDS = {"Negative Film": "negative-color", "Positive Film": "positive"}

#: Output settings when a recipe does not give them.
DEFAULT_OUTPUT = {"depth": "8", "icc": None, "size": None}

_TOP_KEYS = ("schema", "source", "ops", "output", "app")
_SOURCE_KEYS = ("path", "sha256", "size", "kind")
_SHA256 = re.compile(r"[0-9a-f]{64}")
_NO_LEVELS = (0, 1.0, 255)
_HASH_CHUNK = 1 << 20

#: Appended to the capture's FULL file name: ``x.tiff`` -> ``x.tiff.lumenosity.json``.
SIDECAR_SUFFIX = ".lumenosity.json"

#: Every sidecar suffix that is read, best first: the current one, then
#: the one written before the rename. Only :data:`SIDECAR_SUFFIX` is ever
#: written (issue #420).
READ_SIDECAR_SUFFIXES = (SIDECAR_SUFFIX, legacy_names.SIDECAR_SUFFIX)

#: The preview window's software-setting defaults (an exposure with no ops).
EXPOSURE_DEFAULTS = {
    "heal": False,
    "heal_sensitivity": 50,
    "wb_gains": None,
    "profile": None,
    "levels": (0, 1.0, 255),
    "grain": 0,
    "sharpen": 0.0,
}

#: The six ops an exposure dict's own keys hold — exactly the ops
#: :func:`exposure_to_recipe` writes (issue #141). Everything else an
#: exposure carries lives in its ``"extra_ops"`` list (issue #158).
LEGACY_EXPOSURE_OPS = frozenset(
    ("defect_repair", "neutral", "film_look", "levels", "grain", "sharpen")
)


def _check_keys(name, data, allowed, required=()):
    if not isinstance(data, dict):
        raise ValueError(f"{name} must be an object, got {data!r}")
    unknown = sorted(str(key) for key in data if key not in allowed)
    if unknown:
        raise ValueError(f"{name} has unknown key(s): {', '.join(unknown)}")
    missing = [key for key in required if key not in data]
    if missing:
        raise ValueError(f"{name} is missing key(s): {', '.join(missing)}")


def _check_size(name, value):
    if (
        not isinstance(value, (list, tuple))
        or len(value) != 2
        or any(isinstance(v, bool) or not isinstance(v, int) or v < 1 for v in value)
    ):
        raise ValueError(f"{name} must be [width, height] ints >= 1, got {value!r}")
    return [value[0], value[1]]


def _check_source(source):
    if source is None:
        return None
    _check_keys("source", source, _SOURCE_KEYS, _SOURCE_KEYS)
    path = source["path"]
    if not isinstance(path, str) or not path:
        raise ValueError(f"source.path must be a non-empty string, got {path!r}")
    sha = source["sha256"]
    if not isinstance(sha, str) or not _SHA256.fullmatch(sha):
        raise ValueError(f"source.sha256 must be 64 lowercase hex digits, got {sha!r}")
    kind = source["kind"]
    if not isinstance(kind, str) or kind not in SOURCE_KINDS:
        raise ValueError(
            f"source.kind must be one of {', '.join(SOURCE_KINDS)}; got {kind!r}"
        )
    return {
        "path": path,
        "sha256": sha,
        "size": _check_size("source.size", source["size"]),
        "kind": kind,
    }


def _check_output(output):
    _check_keys("output", output, tuple(DEFAULT_OUTPUT))
    merged = {**DEFAULT_OUTPUT, **output}
    if not isinstance(merged["depth"], str) or merged["depth"] not in depth.OUTPUT_DEPTHS:
        raise ValueError(
            f"output.depth must be one of {', '.join(depth.OUTPUT_DEPTHS)}; "
            f"got {merged['depth']!r}"
        )
    profile = merged["icc"]
    if profile is not None and (
        not isinstance(profile, str) or profile not in icc.NAMED_PROFILES
    ):
        raise ValueError(
            f"output.icc must be null or one of {', '.join(icc.NAMED_PROFILES)}; "
            f"got {profile!r}"
        )
    size = merged["size"]
    return {
        "depth": merged["depth"],
        "icc": profile,
        "size": None if size is None else _check_size("output.size", size),
    }


#: Raised, in place of a plain ``ValueError``, when the ONLY problem with a
#: recipe is an op id or op version this build does not implement: the file
#: is valid and was saved by a newer version (issue #159). A ``ValueError``,
#: so ``except ValueError`` callers keep working.
NewerRecipeError = oplib.NewerOpError


@dataclass
class Recipe:
    """One validated, normalised recipe. Construction raises ValueError."""

    ops: list = field(default_factory=list)
    source: dict = None
    output: dict = field(default_factory=lambda: dict(DEFAULT_OUTPUT))
    app: str = None

    def __post_init__(self):
        # A newer op is reported only once everything else has checked
        # out: a broken source or output block outranks it (issue #159).
        newer = None
        try:
            self.ops = oplib.validate_ops(self.ops)
        except NewerRecipeError as exc:
            newer = exc
        self.source = _check_source(self.source)
        self.output = _check_output(self.output)
        if self.app is not None and not isinstance(self.app, str):
            raise ValueError(f"app must be a string, got {self.app!r}")
        if newer is not None:
            raise newer

    @classmethod
    def from_dict(cls, data):
        """Build from parsed JSON; raises ValueError on anything malformed."""
        _check_keys("recipe", data, _TOP_KEYS, ("schema", "ops"))
        if data["schema"] not in READ_SCHEMAS:
            raise ValueError(
                f"unsupported recipe schema {data['schema']!r} (this build reads "
                f"{' or '.join(repr(schema) for schema in READ_SCHEMAS)})"
            )
        return cls(
            ops=data["ops"],
            source=data.get("source"),
            output=data.get("output", DEFAULT_OUTPUT),
            app=data.get("app"),
        )

    def to_dict(self):
        """A JSON-ready dict (a deep copy); ``app`` only when set."""
        data = {
            "schema": SCHEMA,
            "source": copy.deepcopy(self.source),
            "ops": copy.deepcopy(self.ops),
            "output": copy.deepcopy(self.output),
        }
        if self.app is not None:
            data["app"] = self.app
        return data


def load(path):
    """Read a recipe JSON file; raises ValueError when it is not a valid recipe."""
    text = Path(path).read_text(encoding="utf-8")
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise ValueError(f"{path} is not valid JSON: {exc}") from None
    return Recipe.from_dict(data)


def save(recipe, path):
    """Write ``recipe`` as UTF-8 JSON to ``path`` (must end in ``.json``).

    The write is atomic (temporary file, then ``os.replace``), so a
    failed save never leaves a half-written recipe. The ``.json`` rule
    keeps a recipe from ever overwriting an image. Returns the Path.
    """
    if not isinstance(recipe, Recipe):
        raise ValueError(f"save needs a Recipe, got {recipe!r}")
    target = Path(path)
    if target.suffix.lower() != ".json":
        raise ValueError(f"recipe path must end in .json, got {str(path)!r}")
    text = json.dumps(recipe.to_dict(), indent=2, ensure_ascii=False) + "\n"
    tmp = target.with_name(target.name + ".tmp")
    try:
        with open(tmp, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
        os.replace(tmp, target)
    finally:
        if tmp.exists():
            tmp.unlink()
    return target


def source_kind_for_film_type(film_type):
    """The source kind a capture scanned with ``film_type`` records (issue #92).

    ``"Positive Film"`` -> ``"positive"``, ``"Negative Film"`` ->
    ``"negative-color"``; anything else (``None`` for a flatbed scan) ->
    ``"unknown"``. Never raises.
    """
    if not isinstance(film_type, str):
        return "unknown"
    return FILM_TYPE_KINDS.get(film_type, "unknown")


def source_from_file(path, kind="unknown"):
    """A ``source`` block for an image file, read-only.

    The SHA-256 is streamed in chunks and the size comes from the image
    header (PIL opens lazily); the file is never written. ``path`` is
    stored as given. Raises ValueError on a bad ``kind``.
    """
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(_HASH_CHUNK), b""):
            digest.update(chunk)
    with Image.open(path) as image:
        width, height = image.size
    return _check_source(
        {
            "path": str(path),
            "sha256": digest.hexdigest(),
            "size": [width, height],
            "kind": kind,
        }
    )


def _points_box(mm):
    """An exposure's ``mm`` box as a ``neutral.points_box_mm`` list, or None.

    None when the exposure has no box or one without an area (the
    points are then saved without a box and load as they did before
    issue #318).
    """
    if mm is None:
        return None
    try:
        return list(oplib.neutral.check_box(mm, "mm"))
    except ValueError:
        return None


def _exposure_look(op):
    """What an exposure's ``profile`` key holds for a ``film_look`` op.

    The id of a look that comes with the app, as always. A photographer's
    own look (issue #91) is a dict of its id and its values, so the
    exposure, like the recipe, never depends on the profile file.
    """
    if oplib.film_look.LOOK_PARAM not in op:
        return op["profile"]
    return {
        key: copy.deepcopy(op[key]) for key in ("profile", oplib.film_look.LOOK_PARAM)
    }


def _look_params(profile):
    """The inverse of :func:`_exposure_look`: the op's params (a NEW dict)."""
    if isinstance(profile, dict):
        return copy.deepcopy(profile)
    return {"profile": profile}


def exposure_to_recipe(exposure, source=None):
    """Translate a preview-window exposure dict into a :class:`Recipe`.

    The rules copy the pre-recipe ``apply_exposure_adjustments``
    exactly (``studio/ui/preview_window.py`` before issue #71), so
    output bytes and step names do not change:

    - ``heal`` truthy: ``defect_repair`` at ``heal_sensitivity`` (default 50);
    - ``wb_gains`` truthy: ``neutral`` with those gains (plus the
      ``wb_points`` neutral-point markers as its ``points``, when the
      exposure has any — issue #80 — and the exposure's ``mm`` box they
      belong to as ``points_box_mm``, when it has one with an area —
      issue #318; neither ever changes pixels);
    - ``profile`` truthy: ``film_look`` at strength 1.0 (an id, or for a
      photographer's own look its id and values, issue #91);
    - ``levels`` after ``adjust.clamp_levels``, when not ``(0, 1.0, 255)``;
    - ``int(grain) > 0``: ``grain``;
    - ``float(sharpen) > 0``: ``sharpen``.

    Every op is written at version 1. Values are validated by the
    recipe, so invalid settings raise ValueError.
    """
    ops = []
    if exposure.get("heal"):
        ops.append(
            {"op": "defect_repair", "v": 1, "sensitivity": exposure.get("heal_sensitivity", 50)}
        )
    gains = exposure.get("wb_gains")
    if gains:
        neutral = {"op": "neutral", "v": 1, "gains": gains}
        points = exposure.get("wb_points")
        if points:
            # Issue #80: the markers' positions travel with the gains;
            # they never change pixels.
            neutral["points"] = copy.deepcopy(list(points))
            box = _points_box(exposure.get("mm"))
            if box is not None:
                # Issue #318: the box the points are fractions of, so a
                # reload after the box moved puts them back on the film.
                neutral[oplib.neutral.POINTS_BOX_PARAM] = box
        ops.append(neutral)
    profile = exposure.get("profile")
    if profile:
        ops.append({"op": "film_look", "v": 1, **_look_params(profile), "strength": 1.0})
    black, mid, white = adjust.clamp_levels(*tuple(exposure.get("levels") or _NO_LEVELS))
    if (black, mid, white) != _NO_LEVELS:
        ops.append({"op": "levels", "v": 1, "black": black, "mid": mid, "white": white})
    grain = int(exposure.get("grain") or 0)
    if grain > 0:
        ops.append({"op": "grain", "v": 1, "strength": grain})
    sharpen = float(exposure.get("sharpen") or 0.0)
    if sharpen > 0:
        ops.append({"op": "sharpen", "v": 1, "amount": sharpen})
    return Recipe(ops=ops, source=source)


def exposure_settings_from_recipe(recipe):
    """Inverse of exposure_to_recipe: the exposure-dict software keys a recipe sets.

    Returns a NEW dict with exactly the keys heal, wb_gains, profile, levels,
    grain and sharpen, plus heal_sensitivity only when the recipe has a
    defect_repair op and wb_points (the neutral-point markers, or None;
    issue #80) only when it has a neutral op. Absent ops give the "off" value: heal False,
    wb_gains None, profile None, levels (0, 1.0, 255), grain 0, sharpen 0.0.
    Raises ValueError when the exposure dict cannot express the recipe:
    a film_look whose strength is not 1.0, or an op other than the six.
    """
    values = {
        "heal": False,
        "wb_gains": None,
        "profile": None,
        "levels": (0, 1.0, 255),
        "grain": 0,
        "sharpen": 0.0,
    }
    for op in recipe.ops:
        op_id = op["op"]
        if op_id == "defect_repair":
            values["heal"] = True
            values["heal_sensitivity"] = op["sensitivity"]
        elif op_id == "neutral":
            values["wb_gains"] = list(op["gains"])
            values["wb_points"] = copy.deepcopy(op.get("points"))
        elif op_id == "film_look":
            strength = op["strength"]
            if strength != 1.0:
                raise ValueError(
                    f"film_look strength {strength} cannot be stored on an exposure "
                    "(only 1.0)"
                )
            values["profile"] = _exposure_look(op)
        elif op_id == "levels":
            values["levels"] = (op["black"], op["mid"], op["white"])
        elif op_id == "grain":
            values["grain"] = op["strength"]
        elif op_id == "sharpen":
            values["sharpen"] = op["amount"]
        else:
            raise ValueError(f"op {op_id!r} cannot be stored on an exposure")
    return values


def _channel_overrides(op):
    """The R/G/B overrides a ``levels`` op sets (issue #77), else ``{}``."""
    if op["op"] != oplib.levels.ID:
        return {}
    return {
        key: copy.deepcopy(op[key])
        for key in oplib.levels.CHANNEL_PARAMS
        if op.get(key) is not None
    }


def _sharpen_detail(op):
    """The radius/threshold/mode a ``sharpen`` op sets (issue #98), else ``{}``.

    Every detail key the op holds, a v1 default spelled out included,
    so an exposure gives back exactly the op it was given.
    """
    if op["op"] != oplib.sharpen.ID:
        return {}
    return {key: op[key] for key in oplib.sharpen.DETAIL_KEYS if key in op}


def exposure_extra_ops(source_recipe):
    """The part of ``source_recipe`` an exposure keeps in ``"extra_ops"`` (#158).

    An exposure's six legacy keys hold the :data:`LEGACY_EXPOSURE_OPS`
    with one shared levels triple and the sharpen amount; this is
    everything else: every other op (a curve, for example), plus, when
    the ``levels`` op sets R/G/B overrides (issue #77), a ``levels`` op
    carrying only those overrides. Its master values are the identity
    and are never read: the exposure's ``levels`` key holds the master.
    In the same way, when the ``sharpen`` op sets a radius, threshold or
    mode (issue #98, River's option A, 2026-12-22), a ``sharpen`` op
    carrying only those at amount 0: the exposure's ``sharpen`` key
    holds the amount. An amount-only ``sharpen`` op adds nothing, so an
    exposure that only sets the six keeps no extra ops and its scan
    keeps today's bytes.

    Returns NEW deep-copied op dicts in canonical order (the recipe's
    own order). ValueError when ``source_recipe`` is not a Recipe.
    """
    if not isinstance(source_recipe, Recipe):
        raise ValueError(f"exposure_extra_ops needs a Recipe, got {source_recipe!r}")
    extra = []
    for op in source_recipe.ops:
        if op["op"] not in LEGACY_EXPOSURE_OPS:
            extra.append(copy.deepcopy(op))
            continue
        overrides = _channel_overrides(op)
        if overrides:
            extra.append(
                oplib.validate_op(
                    {"op": oplib.levels.ID, "v": oplib.levels.VERSION, **overrides}
                )
            )
        detail = _sharpen_detail(op)
        if detail:
            extra.append(
                oplib.validate_op(
                    {"op": oplib.sharpen.ID, "v": oplib.sharpen.VERSION, **detail}
                )
            )
    return extra


def with_extra_ops(base, extra_ops):
    """A NEW Recipe: ``base`` plus ``extra_ops`` in canonical order (#158).

    ``base`` holds an exposure's six settings (no R/G/B levels values);
    ``extra_ops`` is what :func:`exposure_extra_ops` keeps. A ``levels``
    extra op contributes only its R/G/B overrides: they go onto
    ``base``'s ``levels`` op, or onto a master-identity one when
    ``base`` has none (an exposure omits identity levels). A ``sharpen``
    extra op contributes only its radius/threshold/mode (issue #98):
    they go onto ``base``'s ``sharpen`` op, and are dropped when
    ``base`` has none (amount 0 sharpens nothing). Every other extra op
    is added. Source, output and app come from ``base``. Neither input
    is mutated. ValueError on an invalid op, on a ``sharpen`` extra op
    with an amount or with no detail, or on an extra op from
    :data:`LEGACY_EXPOSURE_OPS` other than ``levels`` and ``sharpen``
    (the exposure's own keys hold those).
    """
    if not isinstance(base, Recipe):
        raise ValueError(f"with_extra_ops needs a Recipe, got {base!r}")
    ops_list = [copy.deepcopy(op) for op in base.ops]
    for op in oplib.validate_ops(list(extra_ops or ())):
        if op["op"] == oplib.levels.ID:
            target = next(
                (item for item in ops_list if item["op"] == oplib.levels.ID), None
            )
            if target is None:
                target = oplib.validate_op(
                    {"op": oplib.levels.ID, "v": oplib.levels.VERSION}
                )
                ops_list.append(target)
            target.update(_channel_overrides(op))
        elif op["op"] == oplib.sharpen.ID:
            detail = _sharpen_detail(op)
            if op["amount"] != 0.0 or not detail:
                raise ValueError(
                    "a sharpen extra op holds only radius, threshold and mode: "
                    "the exposure's own settings hold the amount"
                )
            target = next(
                (item for item in ops_list if item["op"] == oplib.sharpen.ID), None
            )
            if target is not None:
                for key in oplib.sharpen.DETAIL_KEYS:
                    target.pop(key, None)
                target.update(detail)
        elif op["op"] in LEGACY_EXPOSURE_OPS:
            raise ValueError(
                f"extra ops cannot hold {op['op']!r}: the exposure's own "
                "settings hold it"
            )
        else:
            ops_list.append(op)
    ops_list.sort(key=lambda op: oplib.CANONICAL_ORDER.index(op["op"]))
    return Recipe(ops=ops_list, source=base.source, output=base.output, app=base.app)


def exposure_full_recipe(exposure, source=None):
    """An exposure's whole recipe: its six settings plus its ``extra_ops`` (#158).

    :func:`exposure_to_recipe` of the exposure, with
    ``exposure["extra_ops"]`` (absent or empty: none) merged in by
    :func:`with_extra_ops`. With no extra ops the result equals
    :func:`exposure_to_recipe`'s. This is the recipe a scan renders and
    its sidecar records, and what the Preview window's Adjustments
    panel shows. ValueError on invalid settings or extra ops.
    """
    return with_extra_ops(
        exposure_to_recipe(exposure, source=source), exposure.get("extra_ops")
    )


def recipe_hash(recipe):
    """SHA-256 of the recipe's canonical JSON (sorted keys, no spaces).

    Stable across a save/load round trip; the export manifest and the
    ``_adjusted.tiff`` ImageDescription both name this hash (issue #74).
    The JSON is :meth:`Recipe.to_dict` with ``"schema"`` set to
    :data:`HASH_SCHEMA`, the id recipes carried before the rename (issue
    #420): a recipe's hash is the same before and after the rename, and
    the same whichever id its file carries.
    """
    if not isinstance(recipe, Recipe):
        raise ValueError(f"recipe_hash needs a Recipe, got {recipe!r}")
    data = recipe.to_dict()
    data["schema"] = HASH_SCHEMA
    text = json.dumps(
        data, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def own_sidecar_paths(capture_path):
    """``capture_path``'s own sidecar names, in the order they are read.

    ``<capture>.lumenosity.json``, the name every save writes, then the
    name sidecars had before the rename (:data:`READ_SIDECAR_SUFFIXES`,
    issue #420). Raises ValueError for an empty path or a path that is itself a
    sidecar, under either name.
    """
    text = str(capture_path) if capture_path is not None else ""
    if not text:
        raise ValueError("sidecar_path needs a capture path")
    if text.endswith(READ_SIDECAR_SUFFIXES):
        raise ValueError(f"{text!r} is already a recipe sidecar")
    return tuple(Path(text + suffix) for suffix in READ_SIDECAR_SUFFIXES)


def sidecar_path(capture_path):
    """The sidecar a save writes beside ``capture_path``: its full name +
    :data:`SIDECAR_SUFFIX`. Refuses a path that is a sidecar under either
    name (ValueError)."""
    return own_sidecar_paths(capture_path)[0]


def current_sidecar_name(name):
    """The sidecar file name ``name`` under the name a save writes now.

    A name that ends in the suffix sidecars had before the rename (the
    later entries of :data:`READ_SIDECAR_SUFFIXES`) ends in
    :data:`SIDECAR_SUFFIX` instead; any other name is returned as it is. A copy of an old sidecar, such as the one an export
    archives, carries the new name with its bytes unchanged (issue #420).
    """
    name = str(name)
    for old in READ_SIDECAR_SUFFIXES[1:]:
        if name.endswith(old):
            return name[: -len(old)] + SIDECAR_SUFFIX
    return name


def own_sidecar(capture_path):
    """``capture_path``'s own sidecar that exists, or None.

    The new name when that file exists, else the old one (issue #420): a
    new file shadows an old one beside the same capture. No fallback to
    another capture's sidecar (that is :func:`find_sidecar`). Raises
    ValueError like :func:`sidecar_path`.
    """
    for candidate in own_sidecar_paths(capture_path):
        if candidate.is_file():
            return candidate
    return None


def sidecar_captures(image_path):
    """The captures whose sidecar may hold ``image_path``'s recipe, best first.

    1. the file itself;
    2. for ``<base>_adjusted<ext>``, the capture ``<base><ext>``;
    3. ``<base>_capture8<ext>`` (deep outputs keep the 8-bit capture under
       that name).
    """
    path = Path(image_path)
    stem, suffix = path.stem, path.suffix
    base = stem[: -len("_adjusted")] if stem.endswith("_adjusted") else stem
    captures = []
    for name in (path.name, f"{base}{suffix}", f"{base}_capture8{suffix}"):
        capture = path.with_name(name)
        if capture not in captures:
            captures.append(capture)
    return captures


def sidecar_candidates(image_path):
    """Sidecar paths that may hold ``image_path``'s recipe, best first.

    For each capture of :func:`sidecar_captures` in turn, its sidecar under
    the new name, then under the name it had before the rename (issue
    #420). So a new file wins over an old one beside the same capture, and
    the file's own old sidecar still wins over its capture's new one.
    """
    candidates = []
    for capture in sidecar_captures(image_path):
        for candidate in own_sidecar_paths(capture):
            if candidate not in candidates:
                candidates.append(candidate)
    return candidates


def find_sidecar(image_path):
    """The first existing candidate sidecar for ``image_path``, or None."""
    for candidate in sidecar_candidates(image_path):
        if candidate.is_file():
            return candidate
    return None


def schema_of(path):
    """The format id the recipe file at ``path`` carries, or None. NEVER raises.

    One of :data:`READ_SCHEMAS` (the export manifest records the id of the
    file it archives, issue #420); None when the file cannot be read or
    carries no id this build reads.
    """
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        schema = data.get("schema") if isinstance(data, dict) else None
    except (OSError, ValueError, TypeError):
        return None
    return schema if isinstance(schema, str) and schema in READ_SCHEMAS else None


#: Where a sidecar this build cannot read is kept (issue #144):
#: ``<capture>`` + this, with ``{n}`` the first free 1, 2, …
UNREADABLE_SUFFIX = ".lumenosity.unreadable-{n}.json"


def unreadable_backup_path(capture_path):
    """The first free ``<capture>.lumenosity.unreadable-<n>.json``."""
    sidecar_path(capture_path)  # the same ValueError for a bad capture path
    n = 1
    while True:
        candidate = Path(str(capture_path) + UNREADABLE_SUFFIX.format(n=n))
        # lexists: a broken symlink is a taken name too, or the
        # exclusive create below would loop on it forever.
        if not os.path.lexists(candidate):
            return candidate
        n += 1


def unreadable_kind(path):
    """Why :func:`load` rejects the file at ``path``. NEVER raises.

    ``None`` when ``path`` is not a file or loads fine; ``"newer"`` when
    the only problem is an op id or op version this build does not
    implement (saved by a newer version, issue #159); ``"corrupt"`` for
    anything else (invalid JSON, a wrong schema, bad parameters, a file
    that cannot be read).
    """
    target = Path(path)
    try:
        if not target.is_file():
            return None
        load(target)
        return None
    except NewerRecipeError:
        return "newer"
    except (OSError, ValueError, TypeError):
        return "corrupt"


def _is_unreadable(target):
    """True when ``target`` is an existing file :func:`load` rejects."""
    return unreadable_kind(target) is not None


#: The one wording for "written by a newer build" (issues #159, #304). Every
#: message and label about a newer file is built from these two, so the
#: sentence never exists in two copies.
NEWER_MARK = "saved by a newer version"
NEWER_VERSION = NEWER_MARK + " of Lumenosity"

#: What the app says when a capture's settings cannot be used, by
#: :func:`load_sidecar` status. ``{then}`` is the follow-on ("starting
#: from" in the Edit pane, "using" elsewhere); the toast always ends
#: "… defaults".
OPEN_NOTES = {
    "corrupt": "Saved settings for {file} could not be read — {then} defaults",
    "newer": "Saved settings for {file} were " + NEWER_VERSION + " — {then} defaults",
}

#: A save that replaced a sidecar this build could not use: the old file
#: was kept as ``{backup}``, by what was wrong with it (issue #144, #159).
KEPT_NOTES = {
    "corrupt": "the settings file this version could not read was kept as {backup}",
    "newer": "the settings file " + NEWER_VERSION + " was kept as {backup}",
}

#: The end of an Apply-preset batch summary: ``{kept}`` files kept, by kind.
BATCH_KEPT_PARTS = {
    "corrupt": "; {kept} settings file(s) this version could not read kept",
    "newer": "; {kept} settings file(s) saved by a newer version kept",
}


def unreadable_note(status, file, then="starting from"):
    """The line for a capture whose settings ``status`` says cannot be used.

    ``status`` is ``"newer"`` or ``"corrupt"`` (anything else is worded as
    corrupt). ``file`` is the capture's file name.
    """
    return OPEN_NOTES.get(status, OPEN_NOTES["corrupt"]).format(file=file, then=then)


def newer_file_note(file):
    """The line for a settings file ``file`` that cannot be applied because
    it was saved by a newer version (the Queue pane's ``Settings File…``)."""
    return f"{file} was {NEWER_VERSION} — nothing was applied"


def kept_note(backup):
    """The note for a save that kept the unreadable settings file ``backup``.

    ``backup`` is the kept file's path; its contents say whether it was
    saved by a newer version or is broken. Its name is what the note shows.
    """
    kind = unreadable_kind(backup)
    return KEPT_NOTES.get(kind, KEPT_NOTES["corrupt"]).format(backup=Path(backup).name)


def batch_kept_part(backups):
    """The summary part for the kept files in ``backups`` (paths); ``""`` if none."""
    counts = {"corrupt": 0, "newer": 0}
    for backup in backups:
        counts[unreadable_kind(backup) or "corrupt"] += 1
    return "".join(
        BATCH_KEPT_PARTS[kind].format(kept=count)
        for kind, count in counts.items()
        if count
    )


def _copy_to_backup(target, capture_path):
    """Keep ``target``'s bytes at the first free backup path; return it.

    A hard link first: atomic, no data copied, and the backup holds the
    original file itself once :func:`save` replaces ``target``. Where
    the folder cannot hold hard links (e.g. a FAT/exFAT scan drive), a
    byte copy instead. Either way the backup name is created
    exclusively, so an earlier backup is never overwritten, and a
    half-written copy is removed. ``target`` itself is left in place.
    Raises OSError when the bytes cannot be kept.
    """
    while True:
        backup = unreadable_backup_path(capture_path)
        try:
            os.link(target, backup)
            return backup
        except FileExistsError:
            continue  # created since the check: take the next number
        except OSError:
            pass  # no hard links here: copy the bytes below
        data = target.read_bytes()
        try:
            handle = open(backup, "xb")
        except FileExistsError:
            continue
        try:
            with handle:
                handle.write(data)
        except BaseException:
            backup.unlink(missing_ok=True)  # no half-written backup
            raise
        return backup


def save_sidecar_with_backup(recipe, capture_path):
    """Write ``recipe`` beside ``capture_path``; return ``(sidecar, backup)``.

    A sidecar can fail :func:`load` because it was written by a NEWER
    build (an op id or op version this one does not have) or was edited
    by hand. Replacing it would destroy those settings (issue #144), so:

    1. its bytes are first kept at the first free
       ``<capture>.lumenosity.unreadable-<n>.json`` (``backup``, a hard
       link or a byte copy); if they cannot be kept, including when the
       file itself cannot be read, OSError is raised and nothing is
       written;
    2. the new sidecar is written atomically (:func:`save`). Only that
       completed write replaces the original;
    3. if the write fails, the backup is removed again and the error
       re-raised: the original stays where it was, untouched, and a
       retry does not pile up duplicate copies.

    ``backup`` is None when there was nothing to keep (no sidecar, or
    a readable one). The capture itself is never opened for writing. A
    sidecar under the name it had before the rename (issue #420) is never
    written, renamed or removed either: the new file shadows it.
    """
    if not isinstance(recipe, Recipe):
        raise ValueError(f"save_sidecar needs a Recipe, got {recipe!r}")
    target = sidecar_path(capture_path)
    if not _is_unreadable(target):
        return save(recipe, target), None
    backup = _copy_to_backup(target, capture_path)
    try:
        save(recipe, target)
    except BaseException:
        backup.unlink(missing_ok=True)  # the original is still in place
        raise
    return target, backup


def save_sidecar(recipe, capture_path):
    """Write ``recipe`` beside ``capture_path``; return the sidecar Path.

    A NEW ``.json`` file: the capture itself is never opened for writing.
    An existing sidecar this build cannot read is kept, never destroyed
    (:func:`save_sidecar_with_backup`, issue #144).
    """
    return save_sidecar_with_backup(recipe, capture_path)[0]


def load_sidecar(image_path):
    """Load ``image_path``'s sidecar recipe. NEVER raises.

    Returns a dict:
    ``status`` is ``"loaded"``, ``"missing"``, ``"newer"`` (valid, but
    saved by a newer version: an op id or op version this build does not
    implement, issue #159) or ``"corrupt"`` (anything else wrong);
    ``recipe`` (the default ``Recipe()`` unless loaded);
    ``path`` (the sidecar Path, or None when missing);
    ``hash`` (``recipe_hash`` of ``recipe``);
    ``message`` (why a newer or corrupt sidecar was rejected, else None).
    """
    try:
        found = find_sidecar(image_path) if image_path else None
    except (OSError, ValueError, TypeError) as exc:
        return _sidecar_result("corrupt", None, None, str(exc))
    return load_sidecar_at(found)


def load_sidecar_at(sidecar):
    """Load the sidecar file ``sidecar`` itself, with no lookup. NEVER raises.

    The same dict as :func:`load_sidecar`; ``sidecar`` None means the
    file has no settings (``"missing"``). For a caller that has already
    chosen which sidecar belongs to a capture (the raw archive, issue
    #195), so no fallback candidate can stand in for it.
    """
    if sidecar is None:
        return _sidecar_result("missing", None, None, None)
    found = None
    try:
        found = Path(sidecar)
        loaded = load(found)
    except NewerRecipeError as exc:
        # Valid, but saved by a newer version (issue #159).
        return _sidecar_result("newer", None, found, str(exc))
    except (OSError, ValueError, TypeError) as exc:
        return _sidecar_result("corrupt", None, found, str(exc))
    return _sidecar_result("loaded", loaded, found, None)


def _sidecar_result(status, loaded, path, message):
    """The :func:`load_sidecar` dict; ``loaded`` None means the default recipe."""
    recipe = loaded if loaded is not None else Recipe()
    return {
        "status": status,
        "recipe": recipe,
        "path": path,
        "hash": recipe_hash(recipe),
        "message": message,
    }


def recipe_to_exposure(recipe):
    """The preview window's software settings for ``recipe``.

    The inverse of :func:`exposure_to_recipe` for every recipe it
    writes. Raises ValueError for anything the Preview window has no
    control for (an op outside the six, or a film look at a strength
    other than 1.0).
    """
    if not isinstance(recipe, Recipe):
        raise ValueError(f"recipe_to_exposure needs a Recipe, got {recipe!r}")
    values = dict(EXPOSURE_DEFAULTS)
    for op in recipe.ops:
        name = op["op"]
        if name == "defect_repair":
            values["heal"] = True
            values["heal_sensitivity"] = op["sensitivity"]
        elif name == "neutral":
            values["wb_gains"] = tuple(op["gains"])
            values["wb_points"] = copy.deepcopy(op.get("points"))
        elif name == "film_look":
            if op["strength"] != 1.0:
                raise ValueError(
                    f"film look strength {op['strength']} has no Preview-window control"
                )
            values["profile"] = _exposure_look(op)
        elif name == "levels":
            values["levels"] = (op["black"], op["mid"], op["white"])
        elif name == "grain":
            values["grain"] = op["strength"]
        elif name == "sharpen":
            values["sharpen"] = op["amount"]
        else:
            raise ValueError(f"op {name!r} has no Preview-window control yet")
    return values


def describe(recipe):
    """Human summary: the step names joined by ", ", or "no adjustments"."""
    labels = oplib.step_labels(recipe.ops)
    return ", ".join(labels) if labels else "no adjustments"


def image_description(recipe):
    """TIFF ImageDescription (tag 270) text naming the recipe hash."""
    return (
        f"Lumenosity adjusted output; recipe {SCHEMA} "
        f"sha256:{recipe_hash(recipe)}"
    )
