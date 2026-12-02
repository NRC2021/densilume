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

Issue: https://github.com/NRC2021/densilume/issues/75

Run from the repo root:

    python3 -m unittest tests.test_edit_io -v
"""

from pathlib import Path

from .recipe import Recipe, load_sidecar, save_sidecar, source_from_file
from .recipe_edit import merge_ops

#: Between a source's stem and the output extension.
EDITED_SUFFIX = "_edited"

#: Extensions accepted as an editable source.
_TIFF_SUFFIXES = (".tif", ".tiff")

#: Shown when a sidecar exists but cannot be read (§3 of the plan).
_UNREADABLE_NOTE = (
    "Saved settings for {file} could not be read — starting from defaults"
)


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


def open_for_edit(src) -> tuple:
    """``(recipe, note_or_None)`` for opening ``src`` in the Edit pane.

    - sidecar valid: its recipe, no note;
    - sidecar missing: a default ``Recipe`` with a fresh source block;
    - sidecar corrupt: that default recipe plus the §3 note
      ``"Saved settings for {file} could not be read — starting from
      defaults"`` (``{file}`` is the file's name).

    Never modifies ``src`` or the sidecar; both are only read.
    """
    loaded = load_sidecar(src)
    if loaded["status"] == "loaded":
        return loaded["recipe"], None
    default = Recipe(ops=[], source=source_from_file(src))
    if loaded["status"] == "corrupt":
        return default, _UNREADABLE_NOTE.format(file=Path(src).name)
    return default, None


def save_edit(src, recipe, render_file=None) -> dict:
    """Render ``recipe`` for ``src`` into a NEW file + its sidecar.

    Never raises. ``render_file`` defaults to
    :func:`studio.render.render_file` (imported inside the function so
    tests can pass a stub). Steps:

    1. build ``saved`` — the recipe's ops/output/app with a FRESH source
       block for ``src`` (the file it now describes);
    2. ``out = edited_output_path(src)`` (never an existing file);
    3. ``render_file(src, saved, out, depth=saved.output["depth"])``;
    4. only when the render succeeded, write the sidecar
       (``recipe.save_sidecar``).

    Returns ``{"ok", "render", "sidecar", "message"}``: ``render`` is the
    new file's path (``None`` when no render was written), ``sidecar``
    the sidecar path (``None`` when not saved), ``message`` empty on a
    clean success and the failure reason (or the renderer's honest
    note) otherwise. A ValueError/OSError anywhere becomes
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
            "message": f"save_edit needs a Recipe, got {recipe!r}",
        }
    render_name = None
    try:
        saved = Recipe(
            ops=list(recipe.ops),
            source=source_from_file(src),
            output=recipe.output,
            app=recipe.app,
        )
        out = edited_output_path(src)
        result = render_file(src, saved, out, depth=saved.output["depth"])
        if not isinstance(result, dict) or not result.get("success"):
            message = (
                str(result.get("error"))
                if isinstance(result, dict) and result.get("error")
                else "the render did not succeed"
            )
            return {"ok": False, "render": None, "sidecar": None, "message": message}
        render_name = str(out)
        sidecar = save_sidecar(saved, src)
        note = result.get("error") if isinstance(result, dict) else None
        return {
            "ok": True,
            "render": render_name,
            "sidecar": str(sidecar),
            "message": str(note) if note else "",
        }
    except Exception as exc:
        return {
            "ok": False,
            "render": render_name,
            "sidecar": None,
            "message": str(exc) or repr(exc),
        }


def apply_preset_to_files(
    paths, ops, render_file=None, stop_check=None, progress=None
) -> list:
    """Merge ``ops`` into each file's saved settings and save the results.

    For each path in order: check ``stop_check()`` (the honest stop —
    BETWEEN files only, so a file already running finishes), open the
    file's saved settings, merge the preset's ops (decision E4: a
    partial merge adds or replaces, never removes) and
    :func:`save_edit` the result. Each entry is that result dict plus
    ``"path"``; ``progress(index, total, result)`` is called after each
    file with a 1-based ``index``.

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
            recipe, _note = open_for_edit(path)
            merged = merge_ops(recipe, ops)
            result = save_edit(path, merged, render_file)
        except Exception as exc:
            result = {
                "ok": False,
                "render": None,
                "sidecar": None,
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
