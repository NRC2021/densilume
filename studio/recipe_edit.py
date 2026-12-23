"""Recipe edit helpers for the Edit pane: selection, merge, undo, clipboard.

Pure stdlib + :mod:`studio.recipe` + :mod:`studio.ops` — no GTK, no
``studio.ui`` (issue #75, PAR-05). Everything raises ``ValueError`` on a
bad parameter and never mutates its inputs:

- :func:`pick_ops` deep-copies a recipe's ops, whole or by id;
- :func:`merge_ops` builds a NEW recipe with pasted/preset ops merged in
  (plan decision E4: a partial merge adds or replaces, never removes);
- :func:`merge_transferable_ops` is that merge for ops from another
  image: it never applies :data:`NON_TRANSFERABLE_OPS` (issue #165) or
  :data:`NON_TRANSFERABLE_PARAMS` (issue #80);
- :class:`RecipeHistory` is the Edit pane's undo/redo stack (decision E6),
  storing ``to_dict()`` snapshots so an undo restores states exactly;
- :class:`RecipeClipboard` (one app-wide :data:`CLIPBOARD`) carries a whole
  recipe or a chosen subset of ops between the Edit pane and the Preview
  window.

:data:`NON_TRANSFERABLE_OPS` never travel between images (decision D4,
issue #96): ``pick_ops`` — and therefore :class:`RecipeClipboard` and
presets saved through it — leaves them out, and every merge of incoming
ops onto another recipe (paste, preset, settings file) goes through
:func:`merge_transferable_ops`, which drops incoming ones and keeps the
target's own (issue #165).

Issue: https://github.com/NRC2021/densilume/issues/75

Run from the repo root:

    python3 -m unittest tests.test_recipe_edit -v
"""

import copy

from . import ops as oplib
from .recipe import Recipe

#: Undo states kept per open file (decision E6: one history per file).
HISTORY_LIMIT = 100

#: Ops that never travel between images (decision D4, issue #96):
#: strokes are tied to positions in one image. ``pick_ops`` — and so
#: :class:`RecipeClipboard` and every preset saved through it — leaves
#: them out, and :func:`merge_transferable_ops` (every paste, preset and
#: settings-file apply, issue #165) never applies them to another recipe.
#: The densitometer's pinned points (issue #81) name positions in one
#: image too, so they stay with it.
NON_TRANSFERABLE_OPS = ("retouch", "densitometer")

#: Params that stay behind when their op travels (issue #80, the same
#: reasoning as decision D4): the ``neutral`` op's ``points`` mark spots
#: in ONE image, and ``points_box_mm`` is the box they belong to (issue
#: #318), so a copied white balance carries its gains only.
NON_TRANSFERABLE_PARAMS = {"neutral": ("points", "points_box_mm")}


def _transferable(op):
    """A deep copy of ``op`` without its :data:`NON_TRANSFERABLE_PARAMS`."""
    dropped = NON_TRANSFERABLE_PARAMS.get(op["op"], ())
    return {key: copy.deepcopy(value) for key, value in op.items() if key not in dropped}


def pick_ops(recipe, op_ids=None) -> list:
    """Deep copies of the recipe's transferable ops, in canonical order.

    ``op_ids=None`` selects every transferable op. Otherwise it is an
    iterable of ``ops.CANONICAL_ORDER`` ids (``ValueError`` for
    anything else); ids the recipe lacks are skipped.
    :data:`NON_TRANSFERABLE_OPS` are
    never returned (decision D4): a recipe's strokes stay with its
    image, so they cannot be copied onto another; for the same reason
    a ``neutral`` op travels without its ``points`` markers
    (:data:`NON_TRANSFERABLE_PARAMS`, issue #80). The result is always
    deep-copied, so the caller may mutate it without touching the
    recipe.
    """
    if not isinstance(recipe, Recipe):
        raise ValueError(f"pick_ops needs a Recipe, got {recipe!r}")
    if op_ids is None:
        wanted = None
    else:
        try:
            candidates = list(op_ids)
        except TypeError:
            raise ValueError(
                f"op_ids must be an iterable of op ids, got {op_ids!r}"
            ) from None
        for op_id in candidates:
            if not isinstance(op_id, str) or op_id not in oplib.CANONICAL_ORDER:
                raise ValueError(
                    f"op id {op_id!r} is not one of "
                    f"{', '.join(oplib.CANONICAL_ORDER)}"
                )
        wanted = set(candidates)
    # Recipe construction already enforces CANONICAL_ORDER, so the
    # recipe's own order is the canonical order.
    return [
        _transferable(op)
        for op in recipe.ops
        if (wanted is None or op["op"] in wanted)
        and op["op"] not in NON_TRANSFERABLE_OPS
    ]


def merge_ops(recipe, ops, replace_all=False) -> Recipe:
    """A NEW Recipe with ``recipe``'s source/output/app and merged ops.

    ``replace_all=True`` makes the ops list exactly ``ops`` (decision E4,
    whole-recipe paste). Otherwise each incoming op replaces the op with
    the same ``"op"`` id or is added, and the result is sorted by
    ``ops.CANONICAL_ORDER`` index: a partial paste or preset can only add
    or replace settings, never remove one.

    The input recipe and ops are never mutated. Bad ops raise
    ``ValueError`` (validated here and again by the Recipe constructor).
    """
    if not isinstance(recipe, Recipe):
        raise ValueError(f"merge_ops needs a Recipe, got {recipe!r}")
    checked = oplib.validate_ops(ops)
    if replace_all:
        merged = [copy.deepcopy(op) for op in checked]
    else:
        by_id = {op["op"]: copy.deepcopy(op) for op in recipe.ops}
        for op in checked:
            by_id[op["op"]] = copy.deepcopy(op)
        merged = sorted(
            by_id.values(), key=lambda op: oplib.CANONICAL_ORDER.index(op["op"])
        )
    return Recipe(
        ops=merged, source=recipe.source, output=recipe.output, app=recipe.app
    )


def merge_transferable_ops(recipe, ops, replace_all=False) -> Recipe:
    """:func:`merge_ops` that leaves every image's own strokes alone.

    The one merge for ops that come from ANOTHER image — a paste, a
    preset or a settings file (decision D4, issue #165). ``ops`` is
    validated first (``ValueError`` for a bad op, exactly as
    :func:`merge_ops`), then every incoming op in
    :data:`NON_TRANSFERABLE_OPS` is dropped and every other one loses
    its :data:`NON_TRANSFERABLE_PARAMS` (a ``neutral`` op arrives with
    its gains but without the other image's ``points``, issue #80). The
    rest is merged with :func:`merge_ops` (``replace_all`` as there),
    and the target's own non-transferable ops are kept: a whole apply
    replaces only the target's transferable ops, a partial one never
    touches them.

    An incoming ``neutral`` op replaces the target's whole, markers
    included: the white balance now comes from the other image, so the
    target's old markers would no longer explain it (River's decision,
    2026-12-08; the same rule as Load Settings from another capture).

    The input recipe and ops are never mutated; a NEW Recipe is returned.
    """
    if not isinstance(recipe, Recipe):
        raise ValueError(f"merge_transferable_ops needs a Recipe, got {recipe!r}")
    transferable = [
        _transferable(op)
        for op in oplib.validate_ops(ops)
        if op["op"] not in NON_TRANSFERABLE_OPS
    ]
    merged = merge_ops(recipe, transferable, replace_all=replace_all)
    if replace_all:
        own = [
            copy.deepcopy(op)
            for op in recipe.ops
            if op["op"] in NON_TRANSFERABLE_OPS
        ]
        if own:
            merged = merge_ops(merged, own)
    return merged


class RecipeHistory:
    """Undo/redo for one file's recipe (decision E6).

    States are stored as ``to_dict()`` snapshots, never as live Recipe
    objects, so ``undo``/``redo`` restore states exactly. At most
    ``limit`` undo states are kept (plus the current one): pushing beyond
    that drops the oldest undo state.
    """

    def __init__(self, initial, limit=HISTORY_LIMIT):
        if not isinstance(initial, Recipe):
            raise ValueError(f"RecipeHistory needs a Recipe, got {initial!r}")
        if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
            raise ValueError(f"limit must be an int >= 1, got {limit!r}")
        self._limit = limit
        self._states = [initial.to_dict()]
        self._index = 0

    @staticmethod
    def _build(data):
        """A fresh Recipe from a stored snapshot."""
        return Recipe.from_dict(copy.deepcopy(data))

    @property
    def current(self) -> Recipe:
        """A fresh Recipe built from the stored dict."""
        return self._build(self._states[self._index])

    @property
    def can_undo(self) -> bool:
        return self._index > 0

    @property
    def can_redo(self) -> bool:
        return self._index < len(self._states) - 1

    def push(self, recipe) -> bool:
        """Record ``recipe`` as a new state.

        Returns ``False`` and changes nothing when its ``to_dict()``
        equals the current state's. Otherwise the state is stored (deep
        copy), any redo tail is cleared, and the oldest undo state beyond
        ``limit`` is dropped. Raises ``ValueError`` for a non-Recipe.
        """
        if not isinstance(recipe, Recipe):
            raise ValueError(f"push needs a Recipe, got {recipe!r}")
        snapshot = recipe.to_dict()
        if snapshot == self._states[self._index]:
            return False
        del self._states[self._index + 1 :]
        self._states.append(snapshot)
        self._index += 1
        drop = len(self._states) - 1 - self._limit
        if drop > 0:
            del self._states[:drop]
            self._index -= drop
        return True

    def undo(self) -> "Recipe | None":
        """Step back to the previous state, or None when there is none."""
        if not self.can_undo:
            return None
        self._index -= 1
        return self.current

    def redo(self) -> "Recipe | None":
        """Step forward to the state an undo left, or None."""
        if not self.can_redo:
            return None
        self._index += 1
        return self.current

    def reset(self, recipe) -> None:
        """Start over from ``recipe``; both stacks are emptied."""
        if not isinstance(recipe, Recipe):
            raise ValueError(f"reset needs a Recipe, got {recipe!r}")
        self._states = [recipe.to_dict()]
        self._index = 0


class RecipeClipboard:
    """A whole recipe or a chosen subset of its ops, ready to paste.

    :data:`CLIPBOARD` is the one app-wide instance: the Edit pane and the
    Preview window copy and paste through it (decision E5 has no
    shortcuts; the toolbar buttons call these methods).
    """

    def __init__(self):
        self._held = []
        self._whole = False
        self._has_content = False

    def copy(self, recipe, op_ids=None) -> int:
        """Store ``pick_ops(recipe, op_ids)``; return the op count.

        ``op_ids=None`` marks a whole-recipe copy, whose paste replaces
        the target's transferable ops; anything else is a partial copy
        whose paste merges. :data:`NON_TRANSFERABLE_OPS` are never held
        (decision D4). Any copy sets :attr:`has_content`, even a
        whole copy of zero ops.
        """
        held = pick_ops(recipe, op_ids)
        self._held = held
        self._whole = op_ids is None
        self._has_content = True
        return len(held)

    @property
    def has_content(self) -> bool:
        """True after any copy, even of 0 ops when whole."""
        return self._has_content

    def op_ids(self) -> list:
        """Ids held, in order."""
        return [op["op"] for op in self._held]

    def paste_onto(self, recipe) -> Recipe:
        """Merge the held ops onto ``recipe``; a NEW Recipe.

        A whole copy replaces the ops list (``replace_all``), a partial
        copy merges, both through :func:`merge_transferable_ops`. The
        target's own :data:`NON_TRANSFERABLE_OPS` are kept even by a
        whole paste (decision D4: its strokes belong to its image and
        cannot be replaced by another's settings).
        Raises ``ValueError`` ("nothing to paste") when nothing was
        copied.
        """
        if not self._has_content:
            raise ValueError("nothing to paste")
        return merge_transferable_ops(recipe, self._held, replace_all=self._whole)

    def clear(self) -> None:
        """Drop the held ops."""
        self._held = []
        self._whole = False
        self._has_content = False


#: The one app-wide clipboard (Edit pane + Preview window).
CLIPBOARD = RecipeClipboard()
