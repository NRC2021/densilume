"""Open, save and batch-apply for the Edit pane (issue #75, PAR-05).

File I/O only — pure stdlib + :mod:`studio.recipe` + :mod:`studio.recipe_edit`
+ :mod:`studio.render`; no GTK, no ``studio.ui``. The one rule everything
serves: **originals are never modified**. :func:`save_edit` writes a NEW
``<stem>_edited.tiff`` (the first free ``-2``, ``-3``, … name) plus the
source's recipe sidecar; it never overwrites an image.

:func:`edited_output_path` and :func:`open_for_edit` raise ``ValueError``
on bad parameters. :func:`save_edit` and :func:`apply_preset_to_files`
NEVER raise: they return result dicts like
:func:`studio.render.render_file` (``ok``, ``render``, ``sidecar``,
``message``).

Edit documents that are not plain TIFF files (issue #112's raw archive
and future kinds) use :class:`EditTarget`: what the canvas shows, what
the recipe is, and how to save. :func:`file_target` wraps
:func:`open_for_edit` for a plain file; :func:`save_target` saves
through the target's own ``save`` hook and falls back to
:func:`save_edit` — and NEVER raises.

Issue: https://github.com/NRC2021/densilume/issues/75

Run from the repo root:

    python3 -m unittest tests.test_edit_io -v
"""

from dataclasses import dataclass, replace
from pathlib import Path
from typing import Callable

from .ops import engine_notes
from .recipe import (
    BATCH_KEPT_PARTS,
    KEPT_NOTES,
    NewerRecipeError,
    Recipe,
    create_colour,
    kept_note,
    load,
    save_sidecar_with_backup,
    sidecar_path,
    source_from_file,
    unreadable_note,
)
from .recipe import batch_kept_part as recipe_batch_kept_part
from .recipe_edit import merge_transferable_ops

#: Between a source's stem and the output extension.
EDITED_SUFFIX = "_edited"

#: Extensions accepted as an editable source.
_TIFF_SUFFIXES = (".tif", ".tiff")

#: A save that replaced a sidecar this build could not read (issue
#: #144): the old file was kept, never overwritten. ``{backup}`` is the
#: kept copy's file name. This is the wording for a broken file; one
#: saved by a newer version says so instead (:func:`studio.recipe.kept_note`,
#: issue #159, which also words the Edit pane's open note).
UNREADABLE_KEPT_NOTE = KEPT_NOTES["corrupt"]

#: Appended to an Apply-preset batch summary (Edit pane and Queue) when
#: its saves kept settings files this build could not read (issue #144).
#: Files saved by a newer version are counted in their own part (#159).
BATCH_KEPT_PART = BATCH_KEPT_PARTS["corrupt"]


def batch_kept_part(results) -> str:
    """The summary part for ``results`` that kept a ``backup``, else ``""``.

    Broken files read :data:`BATCH_KEPT_PART`; files saved by a newer
    version are counted apart (:func:`studio.recipe.batch_kept_part`).
    """
    return recipe_batch_kept_part(
        item["backup"]
        for item in results
        if isinstance(item, dict) and item.get("backup")
    )


@dataclass(frozen=True)
class EditTarget:
    """One edit document: what to show, what to save, how to save it.

    The seam for edit documents that are not plain TIFF files (issue
    #112's raw archive and future kinds). ``image_path`` is what the
    canvas shows and :func:`studio.render.render_file` reads; ``recipe``
    is the document's current recipe. ``kind`` names the document kind
    (``"file"``, ``"archive"``, future kinds). ``label`` is the
    file-list text; ``None`` means ``Path(image_path).name``. ``save``
    is the document's own save hook (``Callable[[Recipe], dict]``);
    ``None`` means :func:`save_target` falls through to
    :func:`save_edit`.
    """

    image_path: str            # what the canvas shows and render_file reads
    recipe: Recipe
    note: str | None = None
    kind: str = "file"         # "file" | "archive" | future kinds
    label: str | None = None  # file-list text; default Path(image_path).name
    save: Callable[[Recipe], dict] | None = None  # None -> save_edit(image_path, recipe)


def edited_output_path(src) -> Path:
    """The NEW file :func:`save_edit` would write for ``src``.

    ``<dir>/<stem>_edited.tiff``; when that exists (or ``-2`` does, …)
    the first free ``<stem>_edited-<n>.tiff`` is chosen. Never returns
    an existing path and never returns ``src``. Raises ``ValueError``
    when ``src`` is not a ``.tif``/``.tiff`` path.
    """
    path = Path(src)
    if path.suffix.lower() not in _TIFF_SUFFIXES:
        raise ValueError(
            f"editing needs a .tif/.tiff file, got {str(src)!r}"
        )
    candidate = path.with_name(f"{path.stem}{EDITED_SUFFIX}.tiff")
    counter = 1
    while candidate == path or candidate.exists():
        counter += 1
        candidate = path.with_name(f"{path.stem}{EDITED_SUFFIX}-{counter}.tiff")
    return candidate


def open_for_edit(src, working_space="srgb") -> tuple:
    """``(recipe, note_or_None)`` for opening ``src`` in the Edit pane.

    Only ``src``'s OWN sidecar (``recipe.sidecar_path(src)``) is read,
    never :func:`studio.recipe.find_sidecar`'s fallbacks (issue #194):
    an ``_adjusted`` or deep output already has its capture's settings
    baked into its pixels, so loading them would apply them twice.

    - sidecar valid and its ``source.path`` names ``src`` (file name
      only, so a moved folder still matches; ``source.sha256`` is not
      re-hashed, decision D9 of the #74 plan), or it has no source:
      its recipe, no note;
    - sidecar valid, its ``source.path`` names another file, but its
      ``source.sha256`` equals ``src``'s (a capture renamed together
      with its sidecar: the same pixels): its recipe, no note. The hash
      is the one the default source block below computes anyway;
    - sidecar valid but it names another file with other pixels (e.g. a
      raw-archive render's sidecar records the archived capture): a
      default ``Recipe`` with a fresh source block, no note;
    - sidecar missing: that default recipe, no note;
    - sidecar corrupt: that default recipe plus the §3 note
      ``"Saved settings for {file} could not be read — starting from
      defaults"`` (``{file}`` is the file's name);
    - sidecar saved by a newer version (issue #159): the default recipe
      plus ``"Saved settings for {file} were saved by a newer version of
      Lumenosity — starting from defaults"``.

    A default recipe records ``working_space`` (issue #108,
    :func:`studio.recipe.create_colour`); saved settings keep their own.
    Never modifies ``src`` or the sidecar; both are only read.
    """
    status, loaded = _own_sidecar(src)
    if status == "loaded" and _names_file(loaded, src):
        return loaded, None
    default = Recipe(
        ops=[], source=source_from_file(src), colour=create_colour(src, working_space)
    )
    if status == "loaded" and loaded.source["sha256"] == default.source["sha256"]:
        # Renamed together with its capture: the same pixels, so these
        # are still this file's own settings.
        return loaded, None
    if status in ("corrupt", "newer"):
        return default, unreadable_note(status, Path(src).name)
    return default, None


def _own_sidecar(src) -> tuple:
    """``(status, recipe_or_None)`` for ``src``'s own sidecar. Never raises.

    ``status`` is ``"loaded"``, ``"missing"``, ``"newer"`` (saved by a
    newer version, issue #159) or ``"corrupt"``, like
    :func:`studio.recipe.load_sidecar` but with no fallback candidates.
    A sidecar that is not ``"loaded"`` cannot be read, so its source
    block (and the renamed-capture sha check) is never consulted.
    """
    try:
        path = sidecar_path(src)
        if not path.is_file():
            return "missing", None
        return "loaded", load(path)
    except NewerRecipeError:
        return "newer", None
    except (OSError, ValueError, TypeError):
        return "corrupt", None


def _names_file(recipe, src) -> bool:
    """True when ``recipe``'s source is ``src`` by file name, or it has none."""
    source = recipe.source
    if not source or not source.get("path"):
        return True
    return Path(source["path"]).name == Path(src).name


def file_target(src, working_space="srgb") -> EditTarget:
    """An :class:`EditTarget` for the plain image file ``src``.

    A thin wrap of :func:`open_for_edit`: the recipe and the note are
    exactly what it returns, and a bad ``src`` fails exactly as it does
    there (its documented ``ValueError`` on bad parameters included) —
    nothing is caught or rewritten. ``kind`` is ``"file"``, ``label``
    and ``save`` stay ``None``, so :func:`save_target` saves through
    :func:`save_edit`.
    """
    recipe, note = open_for_edit(src, working_space)
    return EditTarget(image_path=str(src), recipe=recipe, note=note)


def _source_kind(recipe) -> str:
    """``recipe``'s ``source.kind``, or ``"unknown"`` without a source (#92)."""
    return (recipe.source or {}).get("kind", "unknown")


def save_edit(src, recipe, render_file=None) -> dict:
    """Render ``recipe`` for ``src`` into a NEW file + its sidecar.

    Never raises. ``render_file`` defaults to
    :func:`studio.render.render_file` (imported inside the function so
    tests can pass a stub). Steps:

    1. build ``saved`` — the recipe's ops/output/app with a FRESH source
       block for ``src`` (the file it now describes), keeping the
       recipe's ``source.kind`` (the scan's Film Type, issue #92);
    2. ``out = edited_output_path(src)`` (never an existing file);
    3. ``render_file(src, saved, out, depth=saved.output["depth"])``;
    4. only when the render succeeded, write the sidecar
       (``recipe.save_sidecar_with_backup``). A sidecar this build
       cannot read is kept as ``<src>.densilume.unreadable-<n>.json``
       once the new one is written (issue #144), and ``message`` says
       so; if the write fails, the old sidecar stays where it was.

    Returns ``{"ok", "render", "sidecar", "backup", "message"}``:
    ``render`` is the new file's path (``None`` when no render was
    written), ``sidecar`` the sidecar path (``None`` when not saved),
    ``backup`` the kept unreadable sidecar's path (``None`` when nothing
    was kept), ``message`` empty on a clean success and the failure
    reason (or the renderer's honest note, the engine that ran when a
    weaker one did, or the kept file's note) otherwise. A ValueError/OSError anywhere becomes
    ``ok=False`` with that message.
    """
    if render_file is None:
        from .render import render_file as _render_file

        render_file = _render_file
    if not isinstance(recipe, Recipe):
        return {
            "ok": False,
            "render": None,
            "sidecar": None,
            "backup": None,
            "message": f"save_edit needs a Recipe, got {recipe!r}",
        }
    render_name = None
    try:
        saved = replace(
            recipe,
            # The kind the scan recorded (its Film Type) stays (#92).
            source=source_from_file(src, kind=_source_kind(recipe)),
        )
        out = edited_output_path(src)
        result = render_file(src, saved, out, depth=saved.output["depth"])
        if not isinstance(result, dict) or not result.get("success"):
            message = (
                str(result.get("error"))
                if isinstance(result, dict) and result.get("error")
                else "the render did not succeed"
            )
            return {
                "ok": False,
                "render": None,
                "sidecar": None,
                "backup": None,
                "message": message,
            }
        render_name = str(out)
        sidecar, backup = save_sidecar_with_backup(saved, src)
        notes = []
        note = result.get("error") if isinstance(result, dict) else None
        if note:
            notes.append(str(note))
        # A save never hides which engine made it (issue #85): when a
        # weaker engine ran — local contrast as the PIL fallback, say —
        # the message names it (River's decision on PR #154).
        notes.extend(engine_notes(result.get("engines") or {}))
        if backup is not None:
            notes.append(kept_note(backup))
        return {
            "ok": True,
            "render": render_name,
            "sidecar": str(sidecar),
            "backup": str(backup) if backup is not None else None,
            "message": "; ".join(notes),
        }
    except Exception as exc:
        return {
            "ok": False,
            "render": render_name,
            "sidecar": None,
            "backup": None,
            "message": str(exc) or repr(exc),
        }


def save_target(target, recipe, render_file=None) -> dict:
    """Save ``recipe`` for ``target``. NEVER raises.

    With no custom ``save`` hook this is exactly
    :func:`save_edit` on ``target.image_path``, and returns its result
    dict (``ok``, ``render``, ``sidecar``, ``backup``, ``message``).
    With a custom ``save`` the hook is called with ``recipe`` and its result is
    returned unchanged. When the hook raises — or ``target`` is not an
    :class:`EditTarget` at all — the failure becomes the same result
    dict with ``ok=False`` and the reason in ``message``; nothing
    propagates to the caller.
    """
    try:
        if target.save is not None:
            return target.save(recipe)
        return save_edit(target.image_path, recipe, render_file)
    except Exception as exc:
        return {
            "ok": False,
            "render": None,
            "sidecar": None,
            "backup": None,
            "message": str(exc) or repr(exc),
        }


def apply_preset_to_files(
    paths, ops, render_file=None, stop_check=None, progress=None,
    replace_all=False, recipes=None, working_space="srgb",
) -> list:
    """Merge ``ops`` into each file's saved settings and save the results.

    For each path in order: check ``stop_check()`` (the honest stop —
    BETWEEN files only, so a file already running finishes), open the
    file's saved settings — or, when ``recipes`` (a mapping of
    ``str(path)`` to :class:`Recipe`) holds the path, take that recipe
    instead, so a caller such as the Edit pane merges into the settings
    it shows, unsaved changes included (issue #197) — merge the preset's ops (decision E4: a
    partial merge adds or replaces, never removes; ``replace_all=True``
    instead REPLACES the whole op set, dropping the ops the preset does
    not carry) and :func:`save_edit` the result. The merge is
    :func:`studio.recipe_edit.merge_transferable_ops` (decision D4, issue
    #165): an incoming op in ``NON_TRANSFERABLE_OPS`` (retouch strokes)
    is never applied, and each file keeps its own, even with
    ``replace_all``. A file without saved settings gets a new recipe in
    ``working_space`` (issue #108). Each entry is that
    result dict plus ``"path"``; ``progress(index, total, result)`` is
    called after each file with a 1-based ``index``.

    Never raises, and a failure on one file does not stop the others.
    """
    try:
        items = list(paths)
    except TypeError:
        return []
    total = len(items)
    results = []
    for index, path in enumerate(items, start=1):
        if stop_check is not None and _safe_stop(stop_check):
            break
        try:
            recipe = recipes.get(str(path)) if recipes is not None else None
            if recipe is None:
                recipe, _note = open_for_edit(path, working_space)
            merged = merge_transferable_ops(recipe, ops, replace_all)
            result = save_edit(path, merged, render_file)
        except Exception as exc:
            result = {
                "ok": False,
                "render": None,
                "sidecar": None,
                "backup": None,
                "message": str(exc) or repr(exc),
            }
        result["path"] = str(path)
        results.append(result)
        if progress is not None:
            try:
                progress(index, total, result)
            except Exception:
                # A broken progress callback must not abort the batch.
                pass
    return results


def _safe_stop(stop_check) -> bool:
    """Read the stop flag; a broken callback is treated as "keep going"."""
    try:
        return bool(stop_check())
    except Exception:
        return False
