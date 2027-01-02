"""SilverFast-style preview window (issue #55, ADR-0009).

A separate, non-modal preview window — "kinda like SilverFast but
more user friendly" — replacing the inline Scan-page preview (issue
#46; ADR-0009 amends ADR-0008). Left: the ``PreviewCanvas`` inside a
``Gtk.ScrolledWindow`` so the preview NEVER draws outside its
container. Top: tool toggle (Draw / Pan / Pick Color), zoom controls,
frame detection with a sensitivity scale, and saved frame layouts
(issue #102) — save the current exposure boxes under a name and load
them back in one click. Right: the exposure
list with "+ Add Exposure": the ALWAYS-VISIBLE capture settings
(brightness/contrast/multi-pass/multi-sampling) in Exposure Settings,
then the reusable Adjustments panel (levels, film profile, sharpen,
grain reduction, Smart Heal, white balance) with live
before/after/split preview (issue #73), then
Test Scan / Scan Selected Exposures… / Scan & Archive (issue #105) /
"Scan once, split into exposures" (issue #107) /
Stop. Bottom: a live RGB + mm readout and the exposure count.

Honesty rules (ADR-0006/0007/0008/0009, same as every other pane):

- Originals are NEVER modified. Every software adjustment runs on a
  NEW image/file; the 8-bit captures and pass files are preserved on
  disk and only ``*_adjusted.tiff`` products carry the adjustments.
- "Smart Heal" is SOFTWARE dust & scratch detection + repair — the
  V550 exposes no infrared channel (ADR-0006). NO "AI", NO "Digital
  ICE" claims anywhere.
- Film stock profiles are inspired by stock characteristics — never
  manufacturer data (``studio/filmprofiles.py``).
- The preview TIFF and the ``_test.tiff`` products are DISPOSABLE
  cache files, not original scans.
- "Scan once, split into exposures" (issue #107) is ONE capture plus
  plain cropping — no trademark, "AI", "ICE" or infrared claims.
  Per-exposure scanner brightness/contrast and multi-pass cannot
  apply in that mode (one capture / several captures needed) and the
  UI says so; the kept ``_splitsource`` capture is never modified.
- Multi-sampling (issue #106) is exactly what its label says: noise
  reduction by averaging N identical passes, aligned and averaged in
  software (the noise falls by about √N at N passes of scan time).
  It supersedes multi-pass per exposure and cannot apply in split
  mode (one capture cannot be multi-sampled).
- Saved frame layouts (issue #102) persist GEOMETRY only (the
  exposure boxes in millimetres) as small JSON records in
  ``~/.config/densilume/layouts/`` — per-exposure scan settings are
  never stored and no scan file is ever touched.

The scan settings (resolution/source/film-type/depth/output path/
batch name) come from the Scan page via ``set_scan_config``; scan
completion is reported through the ``on_scan_completed`` callback
(the Scan page routes outputs to Convert/Queue exactly as before).

Issue: https://github.com/NRC2021/densilume/issues/55
Issue: https://github.com/NRC2021/densilume/issues/141

Run from the repo root:

    python3 -m unittest tests.test_preview_window -v
"""

import copy
import os
import threading
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")
gi.require_version("Pango", "1.0")

from gi.repository import Adw, Gdk, GdkPixbuf, Gtk, GLib, Pango

from PIL import Image

from .. import acquire, adjust, depth, framedetect, jobs, layouts, metadata, pipettes
from .. import filmprofiles, presets, recipe, recipe_edit
from ..jobs import apply_exposure_adjustments, write_adjusted_outputs
from ..ops import CANONICAL_ORDER, step_labels
from ..ops import film_look as film_look_op
from ..ops import levels as levels_op
from ..ops import neutral as neutral_op
from ..ops import sharpen as sharpen_op
from ..adapters import get_all_adapters, new_output_dir
from ..adapters.recovery import run_with_recovery
from ..export import (
    batch_base_name,
    export_scan,
    reserve_batch_index,
    sanitize_batch_name,
)
from . import kit
from .a11y import set_accessible_label
from .adjust_panel import AdjustmentPanel
from .live_preview import LivePreviewController
from .pipette_controller import STALE_TEXT, PipetteController
from .recipe_toolbar import RecipeToolbar
from .shell import shortcuts
from .preview_canvas import (
    MM_PER_INCH,
    PREVIEW_DIR,
    PreviewCanvas,
    format_exposure_label,
    mm_to_scan_area_v2,
    pil_to_texture,
    px_to_mm_v2,
)
from .tools._common import ToolbarRow, settings_column, toolbar_group
from .tools.neutral_tool import format_gains
from . import screen_fit

#: Window geometry and title (issue #55). The window opens at
#: WINDOW_WIDTH x WINDOW_HEIGHT on a screen big enough for it, and no
#: bigger than a smaller screen (issue #406, ``screen_fit``).
WINDOW_TITLE = "Preview — Lumenosity"
WINDOW_WIDTH = 1280
WINDOW_HEIGHT = 800
SIDEBAR_WIDTH = 340

#: Default extra-pass brightness offset when settings are unavailable
#: (moved here from scan_page with the per-exposure flow).
DEFAULT_OFFSET = -40

#: Size of the box "+ Add Exposure" creates, in millimetres, centered
#: in the current view.
NEW_EXPOSURE_MM = (36.0, 24.0)

#: Dropdown suffix marking the built-in starter layouts (issue #102).
BUILT_IN_SUFFIX = " (built-in)"

#: Honest status for rename/delete attempts on a built-in — they are
#: module data, not user files (issue #102).
BUILT_IN_PROTECTED_STATUS = (
    "Built-in layouts can't be renamed or deleted — load it and use "
    "Save… to keep your own copy."
)

#: The confirmation before a saved layout is deleted (issue #255,
#: River 2026-12-25: one of the two actions that ask first).
DELETE_LAYOUT_HEADING = 'Delete layout "{name}"?'
DELETE_LAYOUT_BODY = (
    "Its saved exposure boxes are deleted. Your scans are never touched."
)
DELETE_LAYOUT_LABEL = "Delete"

#: Test Scan products in the DISPOSABLE cache directory. The raw
#: capture is never adjusted in place; when the exposure sets software
#: adjustments the result is written to ``*_test.tiff`` and shown.
TEST_SCAN_CAPTURE = PREVIEW_DIR / "test_scan_capture.tiff"
TEST_SCAN_RESULT = PREVIEW_DIR / "scan_test.tiff"

#: "Scan once, split into exposures" (issue #107) — honest label and
#: trade-off. NO trademark, "AI", "ICE" or infrared wording.
SPLIT_SCAN_LABEL = "Scan once, split into exposures"
SPLIT_SCAN_TOOLTIP = (
    "One capture over the area covering all ticked exposures, then "
    "cropped per exposure. Scanner brightness/contrast and multi-pass "
    "are not applied in this mode."
)
#: Why the scanner-capture controls grey out while the option is on.
SPLIT_CAPTURE_TOOLTIP = (
    "Not applied in \"Scan once, split into exposures\" mode — "
    "brightness and contrast are scanner capture settings, and one "
    "capture covers every ticked exposure."
)
SPLIT_MULTIPASS_TOOLTIP = (
    "Not available in \"Scan once, split into exposures\" mode — "
    "multi-pass needs several captures of the same exposure."
)

#: Multi-sampling (issue #106): noise reduction by averaging N passes.
#: Honest label + trade-off. NO "AI", "ICE", "infrared" or trademark
#: wording anywhere.
MULTISAMPLE_TITLE = "Noise reduction by averaging"
#: Combo items ↔ the exposure dict's ``"multisample"`` value.
MULTISAMPLE_VALUES = (None, 2, 4, 8)
MULTISAMPLE_LABELS = ["Off", "2 passes", "4 passes", "8 passes"]
MULTISAMPLE_TOOLTIP = (
    "Noise reduction by averaging N passes: identical passes are "
    "aligned and averaged, the noise falls by about \u221aN (about half "
    "at 4 passes), and it costs N scanner passes of scan time. "
    "Capture stays 8-bit; the align and average are software."
)
#: Why the multi-pass controls grey out while multi-sampling is on.
MULTIPASS_SUPERSEDED_TOOLTIP = (
    "Multi-sampling supersedes multi-pass here: N identical passes are "
    "aligned and averaged instead of brightness-shifted passes."
)
#: Why the multi-sampling row greys out in split mode.
SPLIT_MULTISAMPLE_TOOLTIP = (
    "Not available in \"Scan once, split into exposures\" mode — "
    "multi-sampling needs several captures, and one capture cannot be "
    "multi-sampled."
)

#: Live adjustment preview (issue #73, PAR-03): the Adjustments
#: group's description, the honest failure status, and the toolbar's
#: before/after/split view buttons (plan §6).
LIVE_PREVIEW_DESCRIPTION = (
    "Changes show live in the selected exposure's box; the scan writes "
    "them to a NEW file. Originals are never modified."
)
LIVE_PREVIEW_FAILED = "Live preview failed: {message}"

#: The next step each error banner gives (issue #255).
SCAN_FAILED_NEXT_STEP = (
    "If the scanner stopped answering, power-cycle it and wait for a solid "
    "green light; then scan again."
)
LAYOUT_FAILED_NEXT_STEP = "Check the layout's name and its file, then try again."
SETTINGS_FAILED_NEXT_STEP = (
    "Check that the scan's folder can be written and has free space, then "
    "save the settings again."
)

#: The actions whose errors the banner keeps apart. ``TEST_SCAN_ACTION``
#: and ``SESSION_ACTION`` are also the keys of those runs on the main
#: window's status bar (#257).
PREVIEW_ACTION = "preview"
TEST_SCAN_ACTION = "test scan"
SESSION_ACTION = "scan session"
LAYOUT_ACTION = "layout"
SETTINGS_ACTION = "settings"

#: Issue #80 (River, 2026-12-21): neutral-point markers stay on their
#: spot of film when an exposure box is moved or resized; the ones the
#: box no longer covers are removed and the gains stay as they were.
MARKERS_DROPPED_TEXT = (
    "Removed {count} neutral point(s) now outside the exposure box — "
    "white-balance gains unchanged: {gains}."
)

#: Load Settings from Capture (issue #141): a sidecar holding tools that
#: never travel to another image (retouch strokes, decision D4) still
#: loads, and the toast names what was left out rather than claiming it
#: all applied. Every other tool in it loads and scans apply it (#158).
SETTINGS_LOADED = "Settings loaded from {name}"
LOADED_LEFT_OUT_PART = "not applied in this window: {tools}"
SETTINGS_LOADED_PARTIAL = SETTINGS_LOADED + " — " + LOADED_LEFT_OUT_PART

#: Load Settings from Capture (issue #300): an exposure holds a film
#: look at full strength only, so a look saved below full strength loads
#: at full strength and the toast says so (River, 2026-12-21: the same
#: rule as Paste and #238's option B). Every other setting still loads.
LOADED_LOOK_FULL_PART = (
    "film profile {profile} loaded at full strength (saved at {percent}%)"
)

#: Save Settings to Capture right after such a load (issue #300): while
#: the user has not changed the look, the file's own strength is kept
#: rather than raised to full, and the toast's "kept" part names it.
LOOK_STRENGTH_KEPT_LABEL = "film profile strength {percent}%"

#: The exposure key remembering the film-look op as Load Settings from
#: Capture read it below full strength (issue #300). Removed as soon as
#: the user changes the exposure's look, pastes or loads other settings.
LOADED_LOOK_KEY = "loaded_film_look"

#: Save Settings to Capture (issue #141): the capture's existing sidecar
#: may hold tools this window has no control for (e.g. retouch strokes
#: painted in the Edit pane). They are carried into the new sidecar, and
#: the toast names them, rather than being silently overwritten.
SETTINGS_SAVED = "Settings saved beside {name}"
SAVED_KEPT_PART = "kept from the existing settings: {tools}"
SETTINGS_SAVED_KEPT = SETTINGS_SAVED + " — " + SAVED_KEPT_PART


def _saved_message(name, kept, backup=None):
    """The Save Settings to Capture toast: the base line plus any parts."""
    parts = [SETTINGS_SAVED.format(name=name)]
    if backup:
        parts.append(recipe.kept_note(backup))
    if kept:
        parts.append(SAVED_KEPT_PART.format(tools=", ".join(kept)))
    return " — ".join(parts)

VIEW_LABEL = "View:"
VIEW_AFTER = "After"
VIEW_AFTER_TOOLTIP = (
    "Show the selected exposure with its adjustments "
    "(\\ switches Before and After)"
)
VIEW_AFTER_ACCESSIBLE = f"{VIEW_AFTER} (adjusted preview)"
VIEW_BEFORE = "Before"
VIEW_BEFORE_TOOLTIP = (
    "Show the selected exposure without adjustments "
    "(\\ switches Before and After)"
)
VIEW_BEFORE_ACCESSIBLE = f"{VIEW_BEFORE} (original preview)"
VIEW_SPLIT = "Split"
VIEW_SPLIT_TOOLTIP = "Left half without adjustments, right half with them"
VIEW_SPLIT_ACCESSIBLE = f"{VIEW_SPLIT} (before and after side by side)"


# The per-exposure pipeline moved to :mod:`studio.jobs` (issue #103).
# These two names stay here under their historical seam because the
# golden tests address them on this module.
adjustment_steps = jobs.adjustment_steps
single_frame_output_pattern = jobs.single_frame_output_pattern


def _source_bounds(source):
    """Source-aware scan-area bounds for mm clamping (never hardcoded)."""
    if source == "Transparency Unit":
        return (acquire.TPU_MAX_X_MM, acquire.TPU_MAX_Y_MM)
    return (acquire.PLATEN_MAX_X_MM, acquire.PLATEN_MAX_Y_MM)


def _built_in_layout(name):
    """The built-in layout dict named ``name`` (issue #102).

    Raises ``ValueError`` when no built-in carries that name — the
    same contract as ``layouts.load_layout`` — so the load path
    treats user and built-in layouts identically.
    """
    for entry in layouts.built_in_layouts():
        if entry["name"] == name:
            return entry
    raise ValueError(f"built-in layout {name!r} not found")


#: The six ops an exposure dict's own keys express — exactly the ops
#: ``recipe.exposure_to_recipe`` writes (issue #141). The rest of what
#: the panel shows is kept in the exposure's ``extra_ops`` (issue #158).
LEGACY_EXPOSURE_OPS = recipe.LEGACY_EXPOSURE_OPS


#: How the toasts name per-channel levels values (issue #77): the
#: exposure's ``levels`` key holds one shared black/mid/white, so R/G/B
#: overrides on a ``levels`` op are, like a non-legacy op, kept in its
#: ``extra_ops`` (issue #158).
PER_CHANNEL_LEVELS_LABEL = "per-channel levels"

#: How the Save Settings to Capture toast names a sharpen radius,
#: threshold or brightness-only it keeps from the existing settings
#: (issue #98, Luz's PR #307 review): named like per-channel levels, so
#: a value the window does not show is never kept silently. Only the
#: kept settings are named, in the tool's order (:func:`_sharpen_kept_label`).
SHARPEN_KEPT_LABEL = "sharpen {settings}"
SHARPEN_KEPT_NAMES = (
    ("radius", "radius"),
    ("threshold", "threshold"),
    ("mode", "brightness-only"),
)


def _channel_overrides(op):
    """The set ``r``/``g``/``b`` overrides of a ``levels`` op, else ``{}``."""
    if op["op"] != levels_op.ID:
        return {}
    return {
        key: op[key]
        for key in levels_op.CHANNEL_PARAMS
        if op.get(key) is not None
    }


def _sharpen_detail(op):
    """The radius/threshold/mode keys a ``sharpen`` op sets (issue #98), else ``{}``."""
    if op["op"] != sharpen_op.ID:
        return {}
    return {key: op[key] for key in sharpen_op.DETAIL_KEYS if key in op}


def _sharpen_shown_key(key):
    """How ``exposure["shown_ops"]`` records a sharpen detail key (issue #98)."""
    return f"{sharpen_op.ID}.{key}"


def _master_only(op):
    """``op`` without the keys an exposure's six settings cannot hold (a NEW dict).

    Per-channel levels keys (issue #77) and a ``sharpen`` op's radius,
    threshold and mode (issue #98) are dropped: the exposure keeps them
    in its ``extra_ops`` (``recipe.exposure_extra_ops``). Other ops come
    back as they are.
    """
    if op["op"] == levels_op.ID:
        dropped = levels_op.CHANNEL_PARAMS
    elif op["op"] == sharpen_op.ID:
        dropped = sharpen_op.DETAIL_KEYS
    else:
        return op
    return {key: value for key, value in op.items() if key not in dropped}


def _full_strength_film_look(source_recipe):
    """A NEW Recipe like ``source_recipe`` with any film look at strength 1.0.

    The exposure dict has no film-look strength (issue #202): the
    Preview window shows and scans a look at full strength only.
    """
    return recipe.Recipe(
        ops=[
            dict(op, strength=1.0) if op["op"] == "film_look" else op
            for op in source_recipe.ops
        ],
        source=source_recipe.source,
        output=source_recipe.output,
        app=source_recipe.app,
    )


def _partial_film_look(source_recipe):
    """``source_recipe``'s film-look op when it is below full strength, else None.

    A NEW dict. An exposure cannot hold that strength (issue #300).
    """
    for op in source_recipe.ops:
        if op["op"] == "film_look" and op["strength"] != 1.0:
            return dict(op)
    return None


def _strength_percent(strength):
    """A film-look strength (0..1) as whole-percent text for the toasts.

    Rounded, but never to a false "0" or "100": only 0.0 reads "0", and
    a strength below 1.0 reads "99" at most.
    """
    value = float(strength) * 100.0
    percent = int(round(value))
    if percent >= 100 and strength < 1.0:
        percent = 99
    elif percent <= 0 < value:
        percent = 1
    return str(percent)


def _look_name(look):
    """A ``film_look`` op's display name; its id when the profile is unknown."""
    own = look.get(film_look_op.LOOK_PARAM)
    if own is not None:
        return own["name"]
    try:
        return filmprofiles.get_profile(look["profile"])["name"]
    except KeyError:
        return str(look["profile"])


def _loaded_look_to_keep(exposure, new_recipe, existing_recipe):
    """The loaded partial look Save Settings to Capture keeps, or None (#300).

    Load Settings from Capture brought the look in at full strength and
    remembered the file's op in ``exposure[LOADED_LOOK_KEY]``; any change
    the user makes to the look (or a paste or another load) removes it.
    While it is there, and the settings file about to be replaced still
    holds exactly that op, and ``new_recipe`` holds the same look at
    full strength, the save keeps the file's strength rather than
    writing a changed one over it.
    """
    loaded = exposure.get(LOADED_LOOK_KEY)
    if not loaded or existing_recipe is None:
        return None
    if loaded not in existing_recipe.ops:
        return None
    shown = next((op for op in new_recipe.ops if op["op"] == "film_look"), None)
    if shown is None or dict(shown, strength=None) != dict(loaded, strength=None):
        return None
    return dict(loaded)


def _with_film_look(source_recipe, look):
    """A NEW Recipe: ``source_recipe`` with its film-look op replaced by ``look``."""
    return recipe.Recipe(
        ops=[dict(look) if op["op"] == "film_look" else op for op in source_recipe.ops],
        source=source_recipe.source,
        output=source_recipe.output,
        app=source_recipe.app,
    )


def _legacy_exposure_recipe(source_recipe):
    """A NEW Recipe holding only ``source_recipe``'s six legacy ops.

    ``recipe.exposure_settings_from_recipe`` and
    ``recipe.recipe_to_exposure`` raise ValueError for any other op, and
    the Adjustments panel carries ops the exposure's six keys cannot
    express (issue #141). Dropping those ops here keeps both helpers
    exact for the ops they do know — a legacy-only recipe behaves
    exactly as before. What it drops is the exposure's ``extra_ops``
    (``recipe.exposure_extra_ops``, issue #158), so the exposure still
    holds the whole recipe and scans apply all of it.

    A ``levels`` op keeps only its master black/mid/white, and a
    ``sharpen`` op only its amount: the per-channel values (issue #77)
    and the radius, threshold and mode (issue #98) go into
    ``extra_ops`` too.
    """
    return recipe.Recipe(
        ops=[
            _master_only(op)
            for op in source_recipe.ops
            if op["op"] in LEGACY_EXPOSURE_OPS
        ]
    )


def _dropped_tool_labels(source_recipe):
    """The step labels of ``source_recipe``'s non-legacy ops, once each, in order.

    The toasts use it to name tools: Load Settings from Capture names
    the tools it left out (issue #141), and Save Settings to Capture the
    tools it kept from the existing file. A ``levels`` op with R/G/B
    overrides contributes :data:`PER_CHANNEL_LEVELS_LABEL` (issue #77).
    """
    labels = []
    for op in source_recipe.ops:
        if op["op"] not in LEGACY_EXPOSURE_OPS:
            labels.extend(step_labels([op]))
        elif _channel_overrides(op):
            labels.append(PER_CHANNEL_LEVELS_LABEL)
    return list(dict.fromkeys(labels))


def _recipe_sharpen_detail(source_recipe):
    """The radius/threshold/mode set on ``source_recipe``'s ``sharpen`` op (issue #98)."""
    found = {}
    for op in source_recipe.ops:
        found.update(_sharpen_detail(op))
    return found


def _with_sharpen_detail(ops_list, detail):
    """NEW op dicts: ``ops_list`` with ``detail`` filled in on its ``sharpen`` op.

    Issue #98. Each key the ``sharpen`` op already sets keeps its own
    value. With no ``sharpen`` op (amount 0) there is nothing to carry
    the detail, so the list comes back unchanged.
    """
    new_ops = [dict(op) for op in ops_list]
    target = next((op for op in new_ops if op["op"] == sharpen_op.ID), None)
    if target is None:
        return new_ops
    for key, value in detail.items():
        target.setdefault(key, value)
    return new_ops


def _panel_overrides(source_recipe):
    """The R/G/B levels overrides set on ``source_recipe``'s ``levels`` op."""
    found = {}
    for op in source_recipe.ops:
        found.update(_channel_overrides(op))
    return found


def _with_overrides(ops_list, overrides, fill_only):
    """NEW op dicts: ``ops_list`` with ``overrides`` on its ``levels`` op.

    A master-identity ``levels`` op is added when there is none (the
    exposure omits an identity levels op). With ``fill_only`` a channel
    the ``levels`` op already overrides keeps its own value.
    """
    new_ops = [dict(op) for op in ops_list]
    if not overrides:
        return new_ops
    target = next((op for op in new_ops if op["op"] == levels_op.ID), None)
    if target is None:
        target = {
            "op": levels_op.ID,
            "v": levels_op.VERSION,
            **{param.name: param.default for param in levels_op.PARAMS},
        }
        new_ops.append(target)
    for key, value in overrides.items():
        if fill_only and target.get(key) is not None:
            continue
        target[key] = value
    return new_ops


def _sorted_recipe(ops_list, like):
    """A NEW Recipe of ``ops_list`` in canonical order; source etc. from ``like``."""
    return recipe.Recipe(
        ops=sorted(ops_list, key=lambda op: CANONICAL_ORDER.index(op["op"])),
        source=like.source,
        output=like.output,
        app=like.app,
    )


def _with_panel_ops(new_recipe, panel_recipe):
    """A NEW Recipe: ``new_recipe`` plus what the panel shows beyond it.

    ``new_recipe`` is built from the exposure's six settings (legacy
    ops, master levels only); ``panel_recipe`` is what the Adjustments
    panel shows for the same exposure. The tools beyond the six (e.g. a
    curve) are added, and the panel's per-channel levels overrides go
    onto the ``levels`` op (issue #77), so Save Settings to Capture
    writes what the window shows (issue #141 review). The same merge
    as ``recipe.exposure_full_recipe`` (issue #158). Source, output and
    app come from ``new_recipe``.
    """
    return recipe.with_extra_ops(new_recipe, recipe.exposure_extra_ops(panel_recipe))


def _shown_keys(shown_recipe):
    """What ``shown_recipe`` holds beyond the six exposure settings.

    The op ids of its other tools (a curve, say), the per-channel
    levels keys (``"r"``, ``"g"``, ``"b"``) its ``levels`` op overrides,
    and ``"sharpen.radius"``, ``"sharpen.threshold"`` and
    ``"sharpen.mode"`` for each of those its ``sharpen`` op sets
    (issue #98).
    The Preview window records these per exposure in
    ``exposure["shown_ops"]`` (see :func:`_note_shown`), so Save
    Settings to Capture can tell a tool the window removed from one it
    never showed (issue #158, assumption 5).
    """
    keys = {
        op["op"] for op in shown_recipe.ops if op["op"] not in LEGACY_EXPOSURE_OPS
    }
    keys.update(_panel_overrides(shown_recipe))
    keys.update(_sharpen_shown_key(key) for key in _recipe_sharpen_detail(shown_recipe))
    return keys


def _note_shown(exposure, shown_recipe):
    """Add ``shown_recipe``'s tools to the exposure's ``shown_ops`` record.

    A NEW sorted list each time, never changed in place, so a Test Scan
    snapshot (a shallow copy of the exposure) never sees a later edit.
    """
    shown = set(exposure.get("shown_ops") or ()) | _shown_keys(shown_recipe)
    exposure["shown_ops"] = sorted(shown)


def _kept_from_existing(new_recipe, existing_recipe, shown):
    """``existing_recipe``'s ops the window never showed, in order.

    ``shown`` holds the op ids this window has shown for the exposure
    (``exposure["shown_ops"]``). An op the window showed and that is
    missing from ``new_recipe`` was removed there on purpose (e.g. a
    curve reset after the scan wrote it to the sidecar), so it is not
    kept (issue #158). An op the window never showed, such as a curve
    drawn in the Edit pane or retouch strokes, is kept: Save Settings
    to Capture never deletes what the window didn't show (River's
    decision on #245's assumption 5, 2026-12-21). An op id
    ``new_recipe`` already holds wins over the saved one, so it is not
    kept either.
    """
    present = {op["op"] for op in new_recipe.ops}
    return [
        op
        for op in existing_recipe.ops
        if op["op"] not in LEGACY_EXPOSURE_OPS
        and op["op"] not in shown
        and op["op"] not in present
    ]


def _overrides_to_keep(new_recipe, existing_recipe, shown):
    """The saved per-channel overrides the window never showed.

    A channel key (``"r"``, ``"g"``, ``"b"``) in ``shown`` was shown by
    the window's Levels tool, so one ``new_recipe`` leaves on the master
    was set so on purpose and is not kept (issue #158). A saved
    override the window never showed (set in the Edit pane) is kept for
    each channel ``new_recipe`` leaves unset.
    """
    current = _panel_overrides(new_recipe)
    return {
        key: value
        for key, value in _panel_overrides(existing_recipe).items()
        if key not in current and key not in shown
    }


def _kept_labels(new_recipe, existing_recipe, shown):
    """How the save toast names what is kept from the existing sidecar."""
    labels = _dropped_tool_labels(
        recipe.Recipe(
            ops=_kept_from_existing(new_recipe, existing_recipe, shown)
        )
    )
    if _overrides_to_keep(new_recipe, existing_recipe, shown):
        labels.append(PER_CHANNEL_LEVELS_LABEL)
    sharpen_label = _sharpen_kept_label(
        _sharpen_detail_to_keep(new_recipe, existing_recipe, shown)
    )
    if sharpen_label is not None:
        labels.append(sharpen_label)
    return labels


def _sharpen_kept_label(kept):
    """How the save toast names the kept sharpen detail ``kept``, or None.

    Issue #98, Luz's PR #307 review: for example ``sharpen radius,
    threshold and brightness-only``, or ``sharpen radius`` when only the
    radius is kept. A kept value equal to v1's is what the panel shows
    already, so it is not named; nor is an all-channel ``mode`` spelled
    out in a file ever called brightness-only.
    """
    names = [
        name
        for key, name in SHARPEN_KEPT_NAMES
        if key in kept and kept[key] != sharpen_op.DETAIL_DEFAULTS[key]
    ]
    if not names:
        return None
    text = names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]
    return SHARPEN_KEPT_LABEL.format(settings=text)


def _sharpen_detail_to_keep(new_recipe, existing_recipe, shown):
    """The saved sharpen radius/threshold/mode the window never showed.

    Issue #98, following :func:`_overrides_to_keep`: a detail key in
    ``shown`` was shown by the window's Sharpen tool, so one
    ``new_recipe`` leaves at its default was set so on purpose and is
    not kept. A saved value the window never showed (set in the Edit
    pane) is kept for each key ``new_recipe``'s ``sharpen`` op leaves
    unset. With no ``sharpen`` op in ``new_recipe`` (amount 0) there is
    nothing to keep it on. The toast names what is kept
    (:func:`_sharpen_kept_label`, Luz's PR #307 review): the panel and
    the next scan from this window use the values the panel shows, so a
    kept one that differs from them is never kept silently.
    """
    if not any(op["op"] == sharpen_op.ID for op in new_recipe.ops):
        return {}
    current = _recipe_sharpen_detail(new_recipe)
    return {
        key: value
        for key, value in _recipe_sharpen_detail(existing_recipe).items()
        if key not in current and _sharpen_shown_key(key) not in shown
    }


def _with_kept_ops(new_recipe, existing_recipe, shown):
    """A NEW Recipe: ``new_recipe`` plus the saved ops the window never showed.

    ``new_recipe`` is what the window shows (the exposure's settings plus
    the panel's other tools); ``existing_recipe`` is the sidecar about to
    be replaced; ``shown`` is what the window has shown for the exposure
    (:func:`_shown_keys`, recorded in ``exposure["shown_ops"]``). The
    ops the window never showed (e.g. an Edit-pane curve or retouch
    strokes) are carried over in :data:`studio.ops.CANONICAL_ORDER`, so
    Save Settings to Capture never drops them (issue #141; #245
    assumption 5). A tool the window showed comes from ``new_recipe``
    alone, so one the window removed stays removed (issue #158). Source
    and app come from ``new_recipe``; an op id ``new_recipe`` already
    holds is not duplicated (the new one wins). The ``output`` block
    (e.g. an Edit-pane depth choice) comes from ``existing_recipe``:
    this window has no output controls, so it has nothing to replace it
    with (issue #144).

    Per-channel levels overrides (issue #77) follow the same rule: a
    channel the window never showed keeps its saved values, on
    ``new_recipe``'s ``levels`` op (whose master values come from the
    exposure), or on a master-identity ``levels`` op when it has none,
    for each channel ``new_recipe`` leaves unset. A saved sharpen
    radius, threshold or mode (issue #98) the window never showed goes
    back onto ``new_recipe``'s ``sharpen`` op the same way
    (:func:`_sharpen_detail_to_keep`).
    """
    ops_list = _with_overrides(
        new_recipe.ops,
        _overrides_to_keep(new_recipe, existing_recipe, shown),
        fill_only=True,
    )
    ops_list = _with_sharpen_detail(
        ops_list, _sharpen_detail_to_keep(new_recipe, existing_recipe, shown)
    )
    merged = _sorted_recipe(
        ops_list + _kept_from_existing(new_recipe, existing_recipe, shown),
        new_recipe,
    )
    return recipe.Recipe(
        ops=merged.ops,
        source=merged.source,
        output=existing_recipe.output,
        app=merged.app,
    )


def _is_own_sidecar(exposure, loaded):
    """True when ``loaded`` (a ``load_sidecar`` result) is ``exposure``'s own.

    That is the sidecar of the capture this exposure was scanned to
    (``capture_path``). Never raises: anything unknown is not its own.
    """
    capture = exposure.get("capture_path")
    found = loaded.get("path")
    if not capture or found is None:
        return False
    try:
        return Path(found).resolve() == recipe.sidecar_path(capture).resolve()
    except (OSError, ValueError, TypeError):
        return False


def _own_points_in_box(neutral, current_mm):
    """A ``neutral`` op's points re-expressed in the exposure's box now (issue #318).

    River's rule (2026-12-21), the same as a box drag: each point stays
    on the spot of film it was picked from. The op's ``points_box_mm``
    is the box the saved points are fractions of; they become fractions
    of ``current_mm`` (the exposure's ``mm`` box) through
    :func:`studio.pipettes.remap_points`, and a point the box no longer
    covers is dropped. Gains are never touched here. Settings saved
    without a box (before #318) give their points as saved, exactly as
    before. A box that cannot be used drops every point, as a drag
    does. Returns a NEW list, possibly empty; never raises.
    """
    points = neutral.get("points") or []
    saved_box = neutral.get(neutral_op.POINTS_BOX_PARAM)
    if not points or saved_box is None:
        return copy.deepcopy(list(points))
    try:
        return pipettes.remap_points(points, saved_box, current_mm)
    except ValueError:
        return []  # a marker that cannot be placed is removed


def _existing_sidecar_recipe(capture):
    """The Recipe in ``capture``'s own sidecar, or None. Never raises.

    Only the exact file Save Settings to Capture would replace is read
    (not :func:`studio.recipe.find_sidecar`'s fallbacks). A missing or
    unreadable sidecar gives None. An unreadable one is then kept as a
    backup by ``recipe.save_sidecar_with_backup``, never overwritten
    (issue #144).
    """
    try:
        path = recipe.sidecar_path(capture)
        return recipe.load(path) if path.is_file() else None
    except (OSError, ValueError, TypeError):
        return None


class PreviewWindow(Adw.Window):
    """The preview window: canvas + tools + per-exposure settings.

    Exposure dicts live on the canvas (see
    ``studio.ui.preview_canvas.PreviewCanvas.make_exposure``); this
    window owns their UI, the detection flow, the Test Scan and the
    "Scan Selected Exposures…" session. Scanner calls happen in
    background threads exactly like the Scan page's, so tests stub
    ``studio.acquire`` and never touch the real V550.
    """

    def __init__(
        self,
        settings=None,
        on_scan_completed=None,
        presets_dir=None,
        profiles_dir=None,
        **kwargs,
    ):
        super().__init__(**kwargs)
        self.set_title(WINDOW_TITLE)
        self.set_default_size(*screen_fit.fit_to_screen(WINDOW_WIDTH, WINDOW_HEIGHT))

        self._settings = settings
        self._on_scan_completed = on_scan_completed
        #: Optional callable -> True while the Scan page scans, so the
        #: single-scanner contract holds across both windows.
        self._busy_elsewhere = None
        #: Optional callable(title) raising a toast on the MAIN
        #: window's overlay (issue #56) — the preview window never
        #: grows a second ToastOverlay (issue #14 owns the one).

        self._scan_config = {
            "resolution": 400,
            "source": "Flatbed",
            "film_type": None,
            "depth_id": "8",
            "output_path": "/tmp/lumenosity_scan.tiff",
            "batch_name": "",
        }

        self._preview_image = None   # PIL image for sampling + crops
        #: The last ``_selected_crop``: (exposure, preview image, box, crop).
        self._last_crop = None
        self._preview_path = None
        self._session_running = False
        self._test_running = False
        self._stop_requested = False
        self._loading = False        # suppress save-on-restore
        self._syncing_tools = False
        self._pulse_source = None
        self._picked = None          # last picked (r, g, b) sample
        self._picked_at = None       # its preview-px point (issue #80)
        self._default_wb_gains = None  # pipette default for new exposures
        self._test_window = None     # keep the Test Scan result alive
        # Batch counter fallback when no Settings is wired (issue #105).
        self._batch_counters = {}

        # Saved frame layouts (issue #102) — tests override this seam.
        self._layout_dir = layouts.default_layouts_dir()
        self._layout_dialog = None  # Save…/Rename… name dialog
        self._layout_name_entry = None
        self._layout_notes_entry = None

        # Named setting presets (issue #75) — injectable for tests.
        self._profiles_dir = profiles_dir
        self._presets_dir = (
            presets_dir if presets_dir is not None else presets.default_presets_dir()
        )

        self._offset_default = DEFAULT_OFFSET
        if self._settings is not None:
            try:
                self._offset_default = int(
                    self._settings.get("multiexposure_offset", DEFAULT_OFFSET)
                )
            except (TypeError, ValueError):
                self._offset_default = DEFAULT_OFFSET

        # Live adjustment preview (issue #73): debounced and
        # generation-checked; finished results land as the canvas
        # overlay (never a second render — the canvas draws both).
        self._live_box = None
        self._live = LivePreviewController(
            self._on_live_result, self._on_live_error
        )

        self._build_ui()

        # Escape stops a running session honestly (between items).
        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self._on_key_pressed)
        self.add_controller(keys)

        # Ctrl+W closes (hides) this window: it has no ``win.`` actions,
        # so it binds the key itself until #261 brings the preview into
        # Capture (Luz, 2027-01-01; ``shortcuts.PREVIEW_CLOSE_KEY``).
        close_keys = Gtk.ShortcutController()
        close_keys.add_shortcut(
            Gtk.Shortcut.new(
                Gtk.ShortcutTrigger.parse_string(shortcuts.PREVIEW_CLOSE_KEY),
                Gtk.NamedAction.new("window.close"),
            )
        )
        self.add_controller(close_keys)

        # Closing hides, never destroys: the window is created once by
        # the Scan page and reused (exposures survive).
        self.connect("close-request", self._on_close_request)

    # --- UI construction -------------------------------------------------

    def _build_ui(self):
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.set_content(outer)

        # The canvas is created first: the toolbar's tool toggles
        # reach it as soon as they are set up.
        self._canvas = PreviewCanvas()

        # --- Errors (issue #255): the top of the window ---
        self._banner = kit.ErrorBanner()
        outer.append(self._banner)

        self._build_toolbar(outer)

        main = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        main.set_margin_top(8)
        main.set_margin_bottom(8)
        main.set_margin_start(12)
        main.set_margin_end(12)
        main.set_vexpand(True)
        outer.append(main)

        # LEFT: the canvas inside a ScrolledWindow — the preview is
        # contained and clipped to its container (issue #55's "the
        # preview free-floats over other widgets" complaint).
        self._scrolled = Gtk.ScrolledWindow()
        self._scrolled.set_policy(
            Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC
        )
        self._scrolled.set_hexpand(True)
        self._scrolled.set_vexpand(True)
        self._canvas.set_tooltip_text(
            "Draw tool: drag empty space to draw an exposure box; drag "
            "inside a box to move it; drag its corner handles to "
            "resize; double-click to zoom to it. Pan tool: drag to "
            "move the view. Pick tool: click to read a pixel's RGB and "
            "mm position. Scroll zooms at the cursor; Delete removes "
            "the selected exposure."
        )
        set_accessible_label(self._canvas, "Preview image with exposure boxes")
        self._canvas.on_exposures_changed = self._on_canvas_exposures_changed
        self._canvas.on_selection_changed = self._on_canvas_selection_changed
        self._canvas.on_pick = self._on_pick
        self._canvas.on_motion = self._on_canvas_motion
        self._canvas.on_box_edited = self._on_canvas_box_edited  # issue #80
        self._canvas.default_multipass = self._default_multipass()
        self._scrolled.set_child(self._canvas)
        main.append(self._scrolled)

        # The status bar is built before the sidebar: the exposure
        # rows update the count label as they are built.
        self._build_status_bar(outer)
        self._build_sidebar(main)

    def _build_toolbar(self, outer):
        # A row of groups that goes on to a second line when the window
        # is narrow (issue #406). Each group keeps its label with its
        # controls while it fits on a line; on a narrower line it wraps
        # too. Every control stays on the toolbar.
        toolbar = ToolbarRow()
        toolbar.add_css_class("preview-toolbar")
        toolbar.set_margin_top(8)
        toolbar.set_margin_start(12)
        toolbar.set_margin_end(12)
        outer.append(toolbar)

        group = ToolbarRow()
        toolbar.append(group)
        tool_label = Gtk.Label(label="Tool:")
        tool_label.add_css_class("dim-label")
        group.append(tool_label)

        self._tool_buttons = {}
        for tool, label in (
            ("draw", "Draw"),
            ("pan", "Pan"),
            ("pick", "Pick Color"),
        ):
            button = Gtk.ToggleButton(label=label)
            button.add_css_class("tool-button")
            button.set_tooltip_text(
                {
                    "draw": "Draw, move and resize exposure boxes",
                    "pan": "Drag to pan the preview (no Ctrl needed)",
                    "pick": "Click to read RGB/mm and set white balance",
                }[tool]
            )
            set_accessible_label(button, f"{label} tool")
            button.connect("toggled", self._make_tool_handler(tool))
            group.append(button)
            self._tool_buttons[tool] = button
        self._tool_buttons["draw"].set_active(True)
        self._tool_buttons["draw"].add_css_class("active-tool")

        group = toolbar_group()
        toolbar.append(group)

        self._zoom_out_button = Gtk.Button.new_from_icon_name(
            "zoom-out-symbolic"
        )
        self._zoom_out_button.add_css_class("tool-button")
        self._zoom_out_button.set_tooltip_text("Zoom out")
        set_accessible_label(self._zoom_out_button, "Zoom out")
        self._zoom_out_button.connect("clicked", lambda b: self._canvas.zoom_out())
        group.append(self._zoom_out_button)

        self._zoom_in_button = Gtk.Button.new_from_icon_name("zoom-in-symbolic")
        self._zoom_in_button.add_css_class("tool-button")
        self._zoom_in_button.set_tooltip_text("Zoom in")
        set_accessible_label(self._zoom_in_button, "Zoom in")
        self._zoom_in_button.connect("clicked", lambda b: self._canvas.zoom_in())
        group.append(self._zoom_in_button)

        self._zoom_fit_button = Gtk.Button(label="Fit")
        self._zoom_fit_button.add_css_class("tool-button")
        self._zoom_fit_button.set_tooltip_text("Fit the whole preview in view")
        set_accessible_label(self._zoom_fit_button, "Fit preview in view")
        self._zoom_fit_button.connect("clicked", lambda b: self._canvas.zoom_fit())
        group.append(self._zoom_fit_button)

        self._zoom_100_button = Gtk.Button(label="100%")
        self._zoom_100_button.add_css_class("tool-button")
        self._zoom_100_button.set_tooltip_text("Show pixels at 1:1")
        set_accessible_label(self._zoom_100_button, "100% zoom")
        self._zoom_100_button.connect("clicked", lambda b: self._canvas.zoom_100())
        group.append(self._zoom_100_button)

        # --- view: before / after / split (issue #73) ---------------------
        group = toolbar_group()
        toolbar.append(group)

        view_label = Gtk.Label(label=VIEW_LABEL)
        view_label.add_css_class("dim-label")
        group.append(view_label)

        view_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        view_box.add_css_class("linked")
        group.append(view_box)
        self._compare_buttons = {}
        first = None
        for mode, label, tooltip, accessible in (
            ("after", VIEW_AFTER, VIEW_AFTER_TOOLTIP, VIEW_AFTER_ACCESSIBLE),
            ("before", VIEW_BEFORE, VIEW_BEFORE_TOOLTIP, VIEW_BEFORE_ACCESSIBLE),
            ("split", VIEW_SPLIT, VIEW_SPLIT_TOOLTIP, VIEW_SPLIT_ACCESSIBLE),
        ):
            button = Gtk.ToggleButton(label=label)
            button.set_tooltip_text(tooltip)
            set_accessible_label(button, accessible)
            button.connect("toggled", self._make_compare_handler(mode))
            if first is None:
                first = button
            else:
                button.set_group(first)
            view_box.append(button)
            self._compare_buttons[mode] = button
        self._compare_buttons["after"].set_active(True)

        group = toolbar_group()
        toolbar.append(group)

        self._detect_button = Gtk.Button(label="Detect Frames")
        self._detect_button.add_css_class("tool-button")
        self._detect_button.set_tooltip_text(
            "Find individual photos in the current preview at the "
            "chosen sensitivity (no new scan)"
        )
        set_accessible_label(self._detect_button, "Detect Frames")
        self._detect_button.connect("clicked", self._on_detect_frames)
        group.append(self._detect_button)

        self._sensitivity_button = Gtk.MenuButton()
        self._show_sensitivity(50)
        self._sensitivity_button.set_tooltip_text(
            "Frame-detection sensitivity (0..100) — higher finds more, "
            "smaller boxes; lower is stricter"
        )
        popover = Gtk.Popover()
        popover_box = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL, spacing=6
        )
        popover_box.set_margin_top(10)
        popover_box.set_margin_bottom(10)
        popover_box.set_margin_start(10)
        popover_box.set_margin_end(10)
        popover_label = Gtk.Label(label="Detection sensitivity")
        popover_label.add_css_class("heading")
        popover_box.append(popover_label)
        self._sensitivity_scale = Gtk.Scale.new_with_range(
            Gtk.Orientation.HORIZONTAL, 0, 100, 1
        )
        self._sensitivity_scale.set_draw_value(False)
        self._sensitivity_scale.set_size_request(220, -1)
        self._sensitivity_scale.set_value(50)
        self._sensitivity_scale.connect(
            "value-changed", self._on_sensitivity_changed
        )
        set_accessible_label(self._sensitivity_scale, "Sensitivity value")
        popover_box.append(self._sensitivity_scale)
        popover.set_child(popover_box)
        self._sensitivity_button.set_popover(popover)
        group.append(self._sensitivity_button)

        # --- saved frame layouts (issue #102) ---------------------------
        # Compact: the saved-layout dropdown plus Save…/Load/Rename…/
        # Delete. Layouts store the exposure-box GEOMETRY only.
        group = toolbar_group()
        toolbar.append(group)

        layouts_label = Gtk.Label(label="Layouts:")
        layouts_label.add_css_class("dim-label")
        group.append(layouts_label)

        self._layout_entries = []
        self._layout_dropdown = Gtk.DropDown()
        self._layout_dropdown.set_size_request(150, -1)
        self._layout_dropdown.set_tooltip_text(
            "Saved exposure-box layouts — geometry only; per-exposure "
            "settings are not stored"
        )
        set_accessible_label(self._layout_dropdown, "Saved layouts")
        group.append(self._layout_dropdown)
        self._refresh_layouts_dropdown()

        self._layout_save_button = Gtk.Button(label="Save…")
        self._layout_save_button.add_css_class("tool-button")
        self._layout_save_button.set_tooltip_text(
            "Save the current exposure boxes as a named layout"
        )
        set_accessible_label(self._layout_save_button, "Save… (layout)")
        self._layout_save_button.connect("clicked", self._on_layout_save_clicked)
        group.append(self._layout_save_button)

        self._layout_load_button = Gtk.Button(label="Load")
        self._layout_load_button.add_css_class("tool-button")
        self._layout_load_button.set_tooltip_text(
            "Replace the current exposure boxes with the chosen layout "
            "(per-exposure settings reset)"
        )
        set_accessible_label(self._layout_load_button, "Load layout")
        self._layout_load_button.connect("clicked", self._on_layout_load_clicked)
        group.append(self._layout_load_button)

        self._layout_rename_button = Gtk.Button(label="Rename…")
        self._layout_rename_button.add_css_class("tool-button")
        self._layout_rename_button.set_tooltip_text(
            "Rename the chosen layout"
        )
        set_accessible_label(self._layout_rename_button, "Rename… (layout)")
        self._layout_rename_button.connect(
            "clicked", self._on_layout_rename_clicked
        )
        group.append(self._layout_rename_button)

        self._layout_delete_button = Gtk.Button(label="Delete")
        self._layout_delete_button.add_css_class("tool-button")
        self._layout_delete_button.set_tooltip_text(
            "Delete the chosen layout (the scans themselves are never "
            "touched)"
        )
        set_accessible_label(self._layout_delete_button, "Delete layout")
        self._layout_delete_button.connect(
            "clicked", self._on_layout_delete_clicked
        )
        group.append(self._layout_delete_button)

    def _build_sidebar(self, main):
        sidebar_scroll = Gtk.ScrolledWindow()
        sidebar_scroll.set_policy(
            Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC
        )
        sidebar_scroll.set_size_request(SIDEBAR_WIDTH, -1)
        sidebar = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        sidebar.add_css_class("preview-sidebar")
        sidebar_scroll.set_child(sidebar)
        # At most 520 px wide; the picture gets the rest (issue #406).
        main.append(settings_column(sidebar_scroll))

        # --- exposure list ------------------------------------------------
        self._exposures_group = Adw.PreferencesGroup(
            title="Exposures",
            description=(
                "Tick the exposures to scan — each scans to its own "
                "file. Click a row to select it for per-exposure "
                "settings."
            ),
        )
        sidebar.append(self._exposures_group)
        self._exposure_rows = []  # [{"row", "check", "remove"}]
        self._rebuild_exposure_rows()

        self._add_button = Gtk.Button(label="+ Add Exposure")
        self._add_button.set_tooltip_text(
            "Add a 36 × 24 mm exposure box centered in the current view"
        )
        set_accessible_label(self._add_button, "+ Add Exposure")
        self._add_button.connect("clicked", self._on_add_exposure)
        sidebar.append(self._add_button)

        # --- per-exposure settings (ALWAYS visible — issue #55) ----------
        self._settings_group = Adw.PreferencesGroup(title="Exposure Settings")
        self._settings_group.set_description(
            "Select an exposure (or add one) to adjust its settings."
        )
        sidebar.append(self._settings_group)

        self._brightness_row = Adw.SpinRow(title="Brightness")
        self._brightness_row.set_adjustment(
            Gtk.Adjustment(
                value=0, lower=-100, upper=100,
                step_increment=1, page_increment=10, page_size=0,
            )
        )
        self._brightness_row.set_tooltip_text(
            "Brightness shift for this exposure, -100 to 100"
        )
        set_accessible_label(self._brightness_row, "Brightness (selected exposure)")
        self._brightness_row.connect(
            "notify::value", self._on_brightness_changed
        )
        self._settings_group.add(self._brightness_row)

        self._contrast_row = Adw.SpinRow(title="Contrast")
        self._contrast_row.set_adjustment(
            Gtk.Adjustment(
                value=0, lower=-100, upper=100,
                step_increment=1, page_increment=10, page_size=0,
            )
        )
        self._contrast_row.set_tooltip_text(
            "Contrast shift for this exposure, -100 to 100"
        )
        set_accessible_label(self._contrast_row, "Contrast (selected exposure)")
        self._contrast_row.connect("notify::value", self._on_contrast_changed)
        self._settings_group.add(self._contrast_row)

        self._multi_switch = Adw.SwitchRow(
            title="Multi-pass capture (auto-align and merge)",
        )
        self._multi_switch.set_subtitle(
            "Scans a second pass at a shifted brightness, automatically "
            "aligns it with the first, and merges the two into ONE file. "
            "Capture stays 8-bit; the align and merge are software."
        )
        set_accessible_label(
            self._multi_switch, "Multi-pass capture (auto-align and merge)"
        )
        self._multi_switch.connect("notify::active", self._on_multi_toggled)
        self._settings_group.add(self._multi_switch)

        self._offset_row = Adw.SpinRow(title="Extra-pass brightness offset")
        self._offset_row.set_adjustment(
            Gtk.Adjustment(
                value=self._offset_default, lower=-100, upper=100,
                step_increment=5, page_increment=25, page_size=0,
            )
        )
        self._offset_row.set_tooltip_text(
            "Extra-pass brightness offset, -100 to 100"
        )
        set_accessible_label(
            self._offset_row, "Extra-pass brightness offset"
        )
        self._offset_row.connect("notify::value", self._on_offset_changed)
        self._settings_group.add(self._offset_row)

        # Noise reduction by averaging N passes (issue #106). Honest
        # label: what it does, the √N law, and the N-passes cost.
        self._multisample_row = Adw.ComboRow(title=MULTISAMPLE_TITLE)
        multisample_model = Gtk.StringList()
        for label in MULTISAMPLE_LABELS:
            multisample_model.append(label)
        self._multisample_row.set_model(multisample_model)
        self._multisample_row.set_selected(0)
        self._multisample_row.set_tooltip_text(MULTISAMPLE_TOOLTIP)
        set_accessible_label(self._multisample_row, MULTISAMPLE_TITLE)
        self._multisample_row.connect(
            "notify::selected", self._on_multisample_changed
        )
        self._settings_group.add(self._multisample_row)

        # --- adjustments: a reusable recipe panel (issue #73) -----------
        # New sharpening starts brightness-only, as in the Edit pane: a
        # scan applies its radius, threshold and mode too (issue #98,
        # River's option A, 2026-12-22).
        self._adjust_panel = AdjustmentPanel(
            settings=self._settings, profiles_dir=self._profiles_dir
        )
        self._adjust_panel.connect("changed", self._on_adjustments_changed)
        # Show clipping (issue #77) is view-only: re-request the live
        # render so the overlay follows the current recipe and box.
        self._adjust_panel.connect(
            "view-changed", lambda _panel: self._request_live_preview()
        )
        self._adjust_panel.tools["neutral"].on_reset = lambda: self.set_status(
            "White balance removed from the selected exposure."
        )
        # Issue #80: the panel's pipettes pick inside the selected
        # exposure's box, sampling its preview crop where each op acts.
        self._pipettes = PipetteController(
            self._canvas,
            self._adjust_panel,
            get_image=self._pipette_image,
            get_box=self._pipette_box,
            set_status=self.set_status,
            set_tool=self._select_canvas_tool,
            get_marker_box=self._marker_box,
            background=True,  # Smart Heal can take seconds (issue #177)
        )
        # An exposure stores only a full-strength film profile, so this
        # window does not offer Profile strength (River, 2026-12-07; the
        # Edit pane keeps it).
        self._adjust_panel.tools["film_look"].set_strength_offered(False)

        # --- copy/paste/presets of exposure settings (issue #75) --------
        # Placed ABOVE the Adjustments panel: the toolbar edits the SAME
        # recipe the panel holds, through the panel's own edit path. No
        # undo here (decision E6) — the Edit pane owns undo/redo.
        self._recipe_toolbar = RecipeToolbar(
            get_recipe=self._adjust_panel.get_recipe,
            set_recipe=self._on_toolbar_set_recipe,
            notify=self.set_status,
            presets_dir=self._presets_dir,
        )
        sidebar.append(self._recipe_toolbar)
        sidebar.append(self._adjust_panel)

        # --- saved settings (issue #74) ---------------------------------
        self._recipe_row = kit.plain_row(title="Saved settings")
        self._recipe_row.set_subtitle("Scan this exposure to save its settings")
        self._save_recipe_button = Gtk.Button(label="Save Settings to Capture")
        self._save_recipe_button.set_valign(Gtk.Align.CENTER)
        self._save_recipe_button.set_tooltip_text(
            "Write this exposure's settings to a .densilume.json file beside "
            "its last capture (the capture itself is never modified)"
        )
        set_accessible_label(self._save_recipe_button, "Save Settings to Capture")
        self._save_recipe_button.connect("clicked", self._on_save_recipe)
        self._recipe_row.add_suffix(self._save_recipe_button)
        self._load_recipe_button = Gtk.Button(label="Load Settings from Capture…")
        self._load_recipe_button.set_valign(Gtk.Align.CENTER)
        self._load_recipe_button.set_tooltip_text(
            "Apply the settings saved beside an earlier capture to this exposure"
        )
        set_accessible_label(self._load_recipe_button, "Load Settings from Capture…")
        self._load_recipe_button.connect("clicked", self._on_load_recipe_clicked)
        self._recipe_row.add_suffix(self._load_recipe_button)
        self._settings_group.add(self._recipe_row)

        # --- scan once, split (issue #107) -------------------------------
        # The scanner-capture controls swap their tooltips and grey out
        # while the option is on (one capture cannot carry per-exposure
        # brightness/contrast; multi-pass and multi-sampling need
        # several captures).
        self._capture_control_tooltips = {
            self._brightness_row: (
                self._brightness_row.get_tooltip_text(),
                SPLIT_CAPTURE_TOOLTIP,
            ),
            self._contrast_row: (
                self._contrast_row.get_tooltip_text(),
                SPLIT_CAPTURE_TOOLTIP,
            ),
            self._multisample_row: (
                self._multisample_row.get_tooltip_text(),
                SPLIT_MULTISAMPLE_TOOLTIP,
            ),
        }
        # The multi-pass controls (switch + extra-pass offset) answer to
        # TWO greying conditions — split mode and multi-sampling
        # superseding them (issues #107/#106) — so they are composed in
        # _update_multipass_controls instead of the loop above.
        self._multi_switch_original_tooltip = self._multi_switch.get_tooltip_text()
        self._offset_row_original_tooltip = self._offset_row.get_tooltip_text()
        self._split_check = Gtk.CheckButton(label=SPLIT_SCAN_LABEL)
        self._split_check.set_tooltip_text(SPLIT_SCAN_TOOLTIP)
        set_accessible_label(self._split_check, SPLIT_SCAN_LABEL)
        self._split_check.connect("toggled", self._on_split_toggled)
        sidebar.append(self._split_check)

        # --- action buttons ----------------------------------------------
        actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        sidebar.append(actions)

        self._test_scan_button = Gtk.Button(label="Test Scan")
        self._test_scan_button.set_tooltip_text(
            "Scan ONLY the selected exposure's box at its current "
            "settings and show the result (originals are never modified)"
        )
        set_accessible_label(self._test_scan_button, "Test Scan")
        self._test_scan_button.connect("clicked", self._on_test_scan)
        actions.append(self._test_scan_button)

        self._scan_exposures_button = Gtk.Button(
            label="Scan Selected Exposures…"
        )
        self._scan_exposures_button.add_css_class("suggested-action")
        self._scan_exposures_button.set_tooltip_text(
            "Scan every ticked exposure to its own file"
        )
        set_accessible_label(
            self._scan_exposures_button, "Scan Selected Exposures…"
        )
        self._scan_exposures_button.connect("clicked", self._on_scan_exposures)
        actions.append(self._scan_exposures_button)

        self._stop_button = Gtk.Button(label="Stop")
        self._stop_button.set_sensitive(False)
        self._stop_button.set_tooltip_text(
            "Stop after the scan in progress (it finishes honestly)"
        )
        set_accessible_label(self._stop_button, "Stop the exposure scans")
        self._stop_button.connect("clicked", self._on_stop_clicked)
        actions.append(self._stop_button)

        # --- Scan & Archive (issue #105) --------------------------------
        archive_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        sidebar.append(archive_box)

        engine_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        engine_label = Gtk.Label(label="Convert with:")
        engine_label.add_css_class("dim-label")
        engine_box.append(engine_label)

        engine_names = ["None"]
        self._engine_adapters = []
        try:
            for adapter in get_all_adapters():
                self._engine_adapters.append(adapter)
                engine_names.append(adapter.name)
        except Exception:
            # Discovery must never keep the window from opening.
            self._engine_adapters = []
            engine_names = ["None"]
        self._engine_dropdown = Gtk.DropDown.new_from_strings(engine_names)
        self._engine_dropdown.set_hexpand(True)
        self._engine_dropdown.set_tooltip_text(
            "Engine for Scan & Archive: \"None\" archives the scans as "
            "captured; a chosen converter runs on each finished scan "
            "(results in converted/, one folder per scan) and its positive "
            "is archived alongside the scan"
        )
        set_accessible_label(
            self._engine_dropdown, "Convert engine for Scan and Archive"
        )
        engine_box.append(self._engine_dropdown)
        archive_box.append(engine_box)

        self._scan_archive_button = Gtk.Button(label="Scan & Archive")
        self._scan_archive_button.set_tooltip_text(
            "Scan every ticked exposure to its own file, optionally "
            "convert each finished scan with the chosen engine, and "
            "archive the results into archive/ (originals are never "
            "modified)"
        )
        set_accessible_label(self._scan_archive_button, "Scan & Archive")
        self._scan_archive_button.connect("clicked", self._on_scan_archive)
        archive_box.append(self._scan_archive_button)

        # --- Add to Scan Jobs (issue #103) ------------------------------
        jobs_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        sidebar.append(jobs_box)

        self._add_to_scan_jobs_button = Gtk.Button(label="Add to Scan Jobs")
        self._add_to_scan_jobs_button.set_sensitive(False)
        self._add_to_scan_jobs_button.set_tooltip_text(
            "Queue every ticked exposure as one scan job for the job "
            "manager — nothing is scanned now"
        )
        set_accessible_label(
            self._add_to_scan_jobs_button, "Add to Scan Jobs"
        )
        self._add_to_scan_jobs_button.connect(
            "clicked", self._on_add_to_scan_jobs
        )
        jobs_box.append(self._add_to_scan_jobs_button)

        # Sensitive only while at least one exposure is ticked (issue
        # #103). The tick boxes are rebuilt with the exposure rows and
        # their toggles never reach the canvas, so the button re-binds
        # each tick box once and re-checks the whole list on every
        # toggle and every exposure-list change.
        previous_exposures_changed = self._canvas.on_exposures_changed

        def exposures_changed_with_scan_jobs():
            if previous_exposures_changed is not None:
                previous_exposures_changed()
            self._sync_add_to_scan_jobs_button()

        self._canvas.on_exposures_changed = exposures_changed_with_scan_jobs
        self._sync_add_to_scan_jobs_button()

    def _sync_add_to_scan_jobs_button(self):
        """Keep "Add to Scan Jobs" sensitive only while a box is ticked.

        Tick boxes live in rebuilt exposure rows and their toggles
        never reach the canvas, so each tick box is bound once (a
        private marker) and the whole list is re-checked on every
        toggle and every exposure-list change (issue #103).
        """
        ticked = False
        for entry in self._exposure_rows:
            check = entry["check"]
            if not getattr(check, "_scan_jobs_toggle_bound", False):
                check._scan_jobs_toggle_bound = True
                check.connect(
                    "toggled",
                    lambda _check: self._sync_add_to_scan_jobs_button(),
                )
            ticked = ticked or bool(check.get_active())
        self._add_to_scan_jobs_button.set_sensitive(ticked)

    def _on_add_to_scan_jobs(self, button):
        """Queue the ticked exposures as one scan job (issue #103).

        A SNAPSHOT: the ticked exposure dicts (box, capture settings,
        adjustments) are deep-copied into one ``studio.jobs.ScanJob``
        whose output mirrors what "Scan Selected Exposures…" would use
        now — later edits here never change the queued job. The job is
        handed to the main window through the root window the Scan page
        already binds for scan completion (the window this one is
        transient for — the same root ``ScanPage._route_outputs`` finds
        for ``on_scan_complete``), duck-typed exactly like that route.
        Nothing is scanned now.
        """
        selected = [
            exposure
            for exposure in self._canvas.exposures
            if exposure.get("checked")
        ]
        if not selected:
            return
        output_path = Path(
            str(
                self._scan_config.get("output_path")
                or "/tmp/lumenosity_scan.tiff"
            )
        )
        batch_name = sanitize_batch_name(
            self._scan_config.get("batch_name") or ""
        )
        if batch_name:
            # Named batch (issue #105): its own folder next to the
            # chosen output path — same layout as the scan session.
            out_dir = output_path.parent / batch_name
        else:
            out_dir = output_path.parent
        job = jobs.ScanJob(
            name=batch_name or output_path.stem or "scan",
            exposures=selected,
            output={
                "dir": str(out_dir),
                "depth": self._scan_config.get("depth_id") or "8",
                "batch_name": batch_name,
                "resolution": int(
                    self._scan_config.get("resolution") or 400
                ),
                "source": self._scan_config.get("source") or "Flatbed",
                "film_type": self._scan_config.get("film_type"),
            },
        )
        root = self.get_transient_for()
        if root is not None and hasattr(root, "add_scan_job"):
            root.add_scan_job(job)

    def _build_status_bar(self, outer):
        bottom = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        bottom.add_css_class("status-bar")
        bottom.set_margin_top(6)
        bottom.set_margin_bottom(8)
        bottom.set_margin_start(12)
        bottom.set_margin_end(12)
        outer.append(bottom)

        self._readout_label = Gtk.Label(label="—")
        self._readout_label.set_halign(Gtk.Align.START)
        self._readout_label.add_css_class("dim-label")
        self._readout_label.set_tooltip_text(
            "RGB and mm position under the cursor"
        )
        bottom.append(self._readout_label)

        self._use_wb_button = Gtk.Button(label="Use as white balance")
        self._use_wb_button.set_sensitive(False)
        self._use_wb_button.set_tooltip_text(
            "Compute white-balance gains from the last picked pixel"
        )
        set_accessible_label(self._use_wb_button, "Use as white balance (picked pixel)")
        self._use_wb_button.connect("clicked", self._on_use_wb)
        bottom.append(self._use_wb_button)

        self._status_label = Gtk.Label()
        self._status_label.set_halign(Gtk.Align.START)
        self._status_label.set_hexpand(True)
        self._status_label.set_ellipsize(Pango.EllipsizeMode.END)
        self._status_label.set_tooltip_text("Preview window status")
        bottom.append(self._status_label)

        self._count_label = Gtk.Label(label="0 exposures")
        self._count_label.set_halign(Gtk.Align.END)
        self._count_label.add_css_class("dim-label")
        self._count_label.set_tooltip_text(
            "Number of exposures in the list"
        )
        bottom.append(self._count_label)

        self._progress_bar = Gtk.ProgressBar()
        self._progress_bar.set_visible(False)
        outer.append(self._progress_bar)

    # --- config / lifecycle ---------------------------------------------

    def set_scan_config(self, config):
        """Install the Scan page's current settings (issue #55).

        Keys: ``resolution``, ``source``, ``film_type``, ``depth_id``,
        ``output_path`` and ``batch_name`` (issue #105) — everything
        Test Scan and the per-exposure session need besides the
        exposure's own settings.
        """
        if config:
            self._scan_config.update(config)

    def set_busy_provider(self, provider):
        """Callable -> True while something ELSE holds the scanner."""
        self._busy_elsewhere = provider

    def is_busy(self):
        """True while this window runs a scan (Test Scan or session)."""
        if self._session_running or self._test_running:
            return True
        provider = self._busy_elsewhere
        return bool(provider()) if provider is not None else False

    def _on_close_request(self, window):
        self.hide()
        return True

    def _make_tool_handler(self, tool):
        def handler(button):
            if self._syncing_tools:
                return
            if button.get_active():
                self._canvas.set_tool(tool)
                if tool != "pick" and getattr(self, "_pipettes", None) is not None:
                    # Issue #80: choosing another tool cancels a waiting
                    # pipette, so a later Pick Color click only reads.
                    self._pipettes.disarm()
                self._syncing_tools = True
                try:
                    for name, other in self._tool_buttons.items():
                        other.set_active(name == tool)
                        if name == tool:
                            other.add_css_class("active-tool")
                        else:
                            other.remove_css_class("active-tool")
                finally:
                    self._syncing_tools = False
            else:
                # Never leave every tool off — keep this one on.
                self._syncing_tools = True
                try:
                    button.set_active(True)
                    button.add_css_class("active-tool")
                finally:
                    self._syncing_tools = False

        return handler

    def _make_compare_handler(self, mode):
        def handler(button):
            if button.get_active():
                self._canvas.set_compare_mode(mode)

        return handler

    def _set_compare_mode(self, mode):
        """Show ``mode`` (after/before/split), e.g. from the \\ shortcut."""
        self._compare_buttons[mode].set_active(True)

    # --- preview landing + detection ------------------------------------

    def show_preview(self, result):
        """Install a finished preview scan and run detection.

        ``result`` is ``acquire.preview_scan``'s dict: the delivered
        pixel size, the COMPUTED per-axis dpi (never the TIFF tag) and
        the output path of the disposable preview TIFF.
        """
        width = int(result.get("width") or 0)
        height = int(result.get("height") or 0)
        dpi = result.get("dpi") or (400.0, 400.0)
        output_path = str(result.get("output_path") or "")
        if width <= 0 or height <= 0 or not output_path:
            self.show_preview_error("The preview scan reported no usable image")
            return
        self._last_crop = None  # let go of the previous preview
        try:
            with Image.open(output_path) as im:
                self._preview_image = im.convert("RGB")
            pixbuf = GdkPixbuf.Pixbuf.new_from_file(output_path)
            texture = Gdk.Texture.new_for_pixbuf(pixbuf)
        except Exception as exc:
            self._preview_image = None
            self.show_preview_error(f"The preview image could not be loaded: {exc}")
            return

        self.clear_preview_error()
        self._preview_path = Path(output_path)
        self._canvas.set_preview(
            texture, (width, height), (float(dpi[0]), float(dpi[1]))
        )
        self._live.cancel()  # the canvas clears its own overlay in set_preview
        self._run_detection()

    def show_preview_error(self, problem):
        """The preview scan failed: a banner with the next step (#255)."""
        self.set_status("")
        self._banner.show(problem, SCAN_FAILED_NEXT_STEP, action=PREVIEW_ACTION)

    def clear_preview_error(self):
        """A new preview scan starts, or one arrived."""
        self._banner.clear(PREVIEW_ACTION)

    def _show_layout_error(self, problem):
        """A layout file action failed: a banner with the next step (#255)."""
        self.set_status("")
        self._banner.show(problem, LAYOUT_FAILED_NEXT_STEP, action=LAYOUT_ACTION)

    def _on_detect_frames(self, button):
        """Re-run detection on the current preview (no new scan)."""
        if self._preview_path is None:
            self.set_status(
                "No preview yet — press Preview on the Scan page first."
            )
            return
        self._run_detection()

    def _on_sensitivity_changed(self, scale):
        self._show_sensitivity(int(scale.get_value()))

    def _show_sensitivity(self, value):
        """Show ``value`` on the Sensitivity button, and in its name.

        The accessible name begins with the words the button shows
        (issue #384), so it changes with the label.
        """
        label = f"Sensitivity: {value}"
        self._sensitivity_button.set_label(label)
        set_accessible_label(self._sensitivity_button, f"{label} (frame detection)")

    def _run_detection(self):
        """Detection is a helper: results become editable exposures.

        ``framedetect`` v2 (issue #53) receives the computed per-axis
        dpi and the sensitivity scale's value, so gaps and minimum
        sizes are physical (mm) and the owner can tune the result.
        """
        if self._preview_path is None:
            self.set_status(
                "No preview yet — press Preview on the Scan page first."
            )
            return
        options = {
            "dpi": tuple(self._canvas.get_dpi()),
            "sensitivity": int(self._sensitivity_scale.get_value()),
        }
        detection = framedetect.detect_frames(str(self._preview_path), options)
        frames = detection.get("frames") or []
        if frames:
            exposures = [
                self._canvas.make_exposure(
                    (box["x0"], box["y0"], box["x1"], box["y1"]),
                    self._canvas.default_multipass,
                )
                for box in frames
            ]
            self._canvas.set_exposures(exposures)
            self.set_status(
                f"{len(self._canvas.exposures)} exposures detected — "
                f"refine the boxes or draw your own"
            )
        else:
            note = (
                detection.get("note")
                or detection.get("error")
                or "no inter-frame gaps found"
            )
            self._canvas.set_exposures([])
            self.set_status(
                f"No exposures detected ({note}) — adjust the strip "
                f"placement so gaps between frames are visible, raise "
                f"the sensitivity, or draw boxes by hand"
            )

    def _default_multipass(self):
        """Multi-pass default for a NEW exposure (settings defaults)."""
        if self._settings is None:
            return None
        if not self._settings.get("multiexposure_enabled", False):
            return None
        try:
            return int(self._settings.get("multiexposure_offset", DEFAULT_OFFSET))
        except (TypeError, ValueError):
            return DEFAULT_OFFSET

    # --- saved frame layouts (issue #102 / PAR-52) ----------------------

    def _refresh_layouts_dropdown(self):
        """Reload the layouts into the dropdown (issue #102).

        User layouts come first (``layouts.list_layouts``), then the
        built-in starter layouts (``layouts.built_in_layouts``) in
        order, each displayed with a `` (built-in)`` suffix. The
        previous selection is kept when its entry is still present.
        """
        previous = self._selected_layout()
        user_names = layouts.list_layouts(self._layout_dir)
        self._layout_entries = [("user", name) for name in user_names]
        self._layout_entries += [
            ("built-in", entry["name"]) for entry in layouts.built_in_layouts()
        ]
        model = Gtk.StringList()
        for kind, name in self._layout_entries:
            model.append(
                f"{name}{BUILT_IN_SUFFIX}" if kind == "built-in" else name
            )
        self._layout_dropdown.set_model(model)
        if self._layout_entries:
            try:
                index = self._layout_entries.index(previous)
            except ValueError:
                index = 0
            self._layout_dropdown.set_selected(index)
        else:
            self._layout_dropdown.set_selected(Gtk.INVALID_LIST_POSITION)

    def _selected_layout(self):
        """``(kind, name)`` of the chosen layout, or None (issue #102).

        ``kind`` is ``"user"`` (a layout file on disk) or ``"built-in"``
        (one of ``layouts.built_in_layouts``); ``name`` is the layout's
        own display name, without the dropdown's suffix.
        """
        index = self._layout_dropdown.get_selected()
        if 0 <= index < len(self._layout_entries):
            return self._layout_entries[index]
        return None

    def _on_layout_save_clicked(self, button):
        """"Save…": save the current exposure boxes as a named layout."""
        if not self._canvas.exposures:
            self.set_status(
                "Nothing to save — draw or detect exposure boxes first."
            )
            return
        self._open_layout_dialog("save").present(self)

    def _on_layout_load_clicked(self, button):
        """"Load": replace the exposure boxes with the chosen layout."""
        self._load_selected_layout()

    def _on_layout_rename_clicked(self, button):
        """"Rename…": ask for a new name for the chosen layout."""
        selected = self._selected_layout()
        if selected is None:
            self.set_status("Select a layout to rename first.")
            return
        if selected[0] == "built-in":
            self.set_status(BUILT_IN_PROTECTED_STATUS)
            return
        self._open_layout_dialog("rename", initial=selected[1]).present(self)

    def _on_layout_delete_clicked(self, button):
        """"Delete": ask, then remove the chosen layout (issue #255).

        Deleting a saved layout is one of the two actions that ask first
        (River, 2026-12-25). Nothing to delete, or a built-in layout,
        only reports, without asking.
        """
        selected = self._selected_layout()
        if selected is None or selected[0] == "built-in":
            self._delete_selected_layout()
            return
        name = selected[1]
        kit.confirm(
            self,
            DELETE_LAYOUT_HEADING.format(name=name),
            DELETE_LAYOUT_BODY,
            DELETE_LAYOUT_LABEL,
            lambda: self._delete_layout_named(name),
        )

    def _open_layout_dialog(self, mode, initial=""):
        """Build the name (+ notes) dialog for Save…/Rename… (issue #102).

        ``mode`` is ``"save"`` or ``"rename"``. Returns the built
        (not yet presented) dialog; the click handlers present it. The
        dialog routes its answer through ``_on_layout_dialog_response``
        to the plain action methods, so the wiring stays
        headless-testable.
        """
        if mode == "save":
            heading = "Save Layout"
            body = (
                "Save the current exposure boxes as a named layout. "
                "Layouts store geometry only — per-exposure settings "
                "are not stored."
            )
            accept_id, accept_label = "save", "Save"
        else:
            heading = "Rename Layout"
            body = "Choose a new name for this layout."
            accept_id, accept_label = "rename", "Rename"
        dialog = Adw.AlertDialog()
        dialog.set_heading_use_markup(False)
        dialog.set_body_use_markup(False)
        dialog.set_heading(heading)
        dialog.set_body(body)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        name_entry = Gtk.Entry()
        name_entry.set_text(initial)
        name_entry.set_placeholder_text("Layout name")
        set_accessible_label(name_entry, "Layout name")
        box.append(name_entry)
        notes_entry = None
        if mode == "save":
            notes_entry = Gtk.Entry()
            notes_entry.set_placeholder_text("Notes (optional)")
            set_accessible_label(notes_entry, "Layout notes")
            box.append(notes_entry)
        dialog.set_extra_child(box)
        dialog.add_response("cancel", "Cancel")
        dialog.add_response(accept_id, accept_label)
        dialog.set_response_appearance(
            accept_id, Adw.ResponseAppearance.SUGGESTED
        )
        dialog.set_default_response(accept_id)
        dialog.set_close_response("cancel")
        self._layout_dialog = dialog
        self._layout_name_entry = name_entry
        self._layout_notes_entry = notes_entry
        dialog.connect("response", self._on_layout_dialog_response)
        return dialog

    def _on_layout_dialog_response(self, dialog, response):
        """Route the Save/Rename dialog's answer to the action."""
        try:
            if response == "save":
                notes = self._layout_notes_entry
                self._save_layout_as(
                    self._layout_name_entry.get_text(),
                    notes.get_text() if notes is not None else "",
                )
            elif response == "rename":
                self._rename_layout_to(self._layout_name_entry.get_text())
        finally:
            # Closing an Adw.AlertDialog that was never presented logs an
            # Adwaita-CRITICAL; tests answer it without presenting it.
            if dialog.get_root() is not None:
                dialog.close()

    def _save_layout_as(self, name, notes=""):
        """Save every exposure's mm box as the named layout (issue #102).

        Geometry only — the layout records ``[left, top, width,
        height]`` mm per exposure and the scan source it was saved
        under. Every ``ValueError`` from ``studio.layouts`` is
        shown in the banner; the app never crashes on a bad name.
        """
        frames = [tuple(exposure["mm"]) for exposure in self._canvas.exposures]
        try:
            layouts.save_layout(
                self._layout_dir,
                name,
                self._scan_config["source"],
                frames,
                notes,
            )
        except ValueError as exc:
            self._show_layout_error(f"Could not save the layout: {exc}")
            return
        self._banner.clear(LAYOUT_ACTION)
        self._refresh_layouts_dropdown()
        self.set_status(
            f'Layout "{str(name).strip()}" saved ({len(frames)} exposure boxes).'
        )

    def _load_selected_layout(self):
        """Load the chosen layout's frames as fresh exposures.

        Works for user and built-in layouts alike (issue #102).
        Requires a live preview (layouts are placed in preview
        millimetres). Each frame is clamped to the source's scan area,
        mapped mm -> preview px at the computed per-axis DPI and made
        a fresh exposure — per-exposure settings reset to defaults by
        design (layouts persist GEOMETRY only).
        """
        selected = self._selected_layout()
        if selected is None:
            self.set_status("Select a layout to load first.")
            return
        if (
            self._canvas.get_preview_px_size() is None
            or self._canvas.get_dpi()[0] <= 0
        ):
            self.set_status(
                "Load a preview first — layouts are placed in preview "
                "millimetres."
            )
            return
        kind, name = selected
        try:
            if kind == "built-in":
                layout = _built_in_layout(name)
            else:
                layout = layouts.load_layout(self._layout_dir, name)
        except ValueError as exc:
            self._show_layout_error(f"Could not load the layout: {exc}")
            return
        self._banner.clear(LAYOUT_ACTION)
        bounds = _source_bounds(self._scan_config["source"])
        clamped = layouts.clamp_frames(layout["frames"], bounds)
        changed = sum(
            1
            for original, box in zip(layout["frames"], clamped)
            if original != box
        )
        dpi_x, dpi_y = self._canvas.get_dpi()

        def px_box(left, top, width, height):
            """mm -> preview px: the exact inverse of px_to_mm_v2."""
            return (
                left * dpi_x / MM_PER_INCH,
                top * dpi_y / MM_PER_INCH,
                (left + width) * dpi_x / MM_PER_INCH,
                (top + height) * dpi_y / MM_PER_INCH,
            )

        exposures = [
            self._canvas.make_exposure(px_box(*box)) for box in clamped
        ]
        self._canvas.set_exposures(exposures)
        status = (
            f'Layout "{layout["name"]}" loaded — {len(exposures)} exposure '
            "boxes"
        )
        if changed:
            status += f" ({changed} boxes clamped to the scan area"
            status += "; per-exposure settings reset)"
        else:
            status += " (per-exposure settings reset)"
        self.set_status(status + ".")

    def _rename_layout_to(self, new_name):
        """Rename the chosen layout to ``new_name`` (issue #102)."""
        old = self._selected_layout()
        if old is None:
            self.set_status("Select a layout to rename first.")
            return
        if old[0] == "built-in":
            self.set_status(BUILT_IN_PROTECTED_STATUS)
            return
        try:
            layouts.rename_layout(self._layout_dir, old[1], new_name)
        except ValueError as exc:
            self._show_layout_error(f"Could not rename the layout: {exc}")
            return
        self._banner.clear(LAYOUT_ACTION)
        self._refresh_layouts_dropdown()
        self.set_status(
            f'Layout "{old[1]}" renamed to "{str(new_name).strip()}".'
        )

    def _delete_selected_layout(self):
        """Delete the chosen layout — never the scans themselves."""
        selected = self._selected_layout()
        if selected is None:
            self.set_status("Select a layout to delete first.")
            return
        if selected[0] == "built-in":
            self.set_status(BUILT_IN_PROTECTED_STATUS)
            return
        self._delete_layout_named(selected[1])

    def _delete_layout_named(self, name):
        """Delete the user layout ``name`` — never the scans themselves."""
        try:
            removed = layouts.delete_layout(self._layout_dir, name)
        except ValueError as exc:
            self._show_layout_error(f"Could not delete the layout: {exc}")
            return
        self._banner.clear(LAYOUT_ACTION)
        self._refresh_layouts_dropdown()
        if removed:
            self.set_status(f'Layout "{name}" deleted.')
        else:
            self.set_status(
                f'Layout "{name}" was already gone — nothing deleted.'
            )

    # --- exposure list ---------------------------------------------------

    def _on_canvas_exposures_changed(self):
        """Canvas state -> rows + labels (the count == list length)."""
        exposures = self._canvas.exposures
        if len(self._exposure_rows) != len(exposures):
            self._rebuild_exposure_rows()
        else:
            self._loading = True
            try:
                for index, exposure in enumerate(exposures):
                    entry = self._exposure_rows[index]
                    entry["row"].set_title(
                        format_exposure_label(index + 1, exposure["mm"])
                    )
                    entry["check"].set_active(bool(exposure.get("checked")))
            finally:
                self._loading = False
        self._update_count_label()
        self._update_exposure_settings()

    def _on_canvas_selection_changed(self):
        self._sync_selection_rows()
        self._update_exposure_settings()

    def _rebuild_exposure_rows(self):
        for entry in self._exposure_rows:
            self._exposures_group.remove(entry["row"])
        self._exposure_rows = []

        for index, exposure in enumerate(self._canvas.exposures):
            row = Adw.ActionRow(
                title=format_exposure_label(index + 1, exposure["mm"])
            )
            row.set_activatable(True)
            row.set_tooltip_text("Select this exposure for per-exposure settings")
            row.connect("activated", self._make_row_handler(index))

            check = Gtk.CheckButton()
            check.set_valign(Gtk.Align.CENTER)
            check.set_active(bool(exposure.get("checked")))
            check.set_tooltip_text("Include this exposure in the scan")
            set_accessible_label(check, f"Scan exposure {index + 1}")
            check.connect("toggled", self._make_check_handler(index))
            row.add_suffix(check)

            remove = Gtk.Button.new_from_icon_name("edit-delete-symbolic")
            remove.set_valign(Gtk.Align.CENTER)
            remove.set_tooltip_text(f"Remove exposure {index + 1}")
            set_accessible_label(remove, f"Remove exposure {index + 1}")
            remove.connect("clicked", self._make_remove_handler(index))
            row.add_suffix(remove)

            self._exposures_group.add(row)
            self._exposure_rows.append(
                {"row": row, "check": check, "remove": remove}
            )

        self._sync_selection_rows()
        self._update_count_label()

    def _make_check_handler(self, index):
        def handler(check):
            if self._loading:
                return
            if 0 <= index < len(self._canvas.exposures):
                self._canvas.exposures[index]["checked"] = bool(check.get_active())

        return handler

    def _make_row_handler(self, index):
        def handler(row):
            self._canvas.set_selected(index)

        return handler

    def _make_remove_handler(self, index):
        def handler(button):
            self._canvas.remove_exposure(index)

        return handler

    def _sync_selection_rows(self):
        selected = self._canvas.get_selected_index()
        for index, entry in enumerate(self._exposure_rows):
            if index == selected:
                entry["row"].add_css_class("selected")
            else:
                entry["row"].remove_css_class("selected")

    def _update_count_label(self):
        """The ONE count: ALWAYS the exposure list's length (issue #55's
        "2 exposures detected" vs 3 rows bug)."""
        count = len(self._canvas.exposures)
        self._count_label.set_text(
            f"{count} exposure" + ("s" if count != 1 else "")
        )

    def _on_add_exposure(self, button):
        """"+ Add Exposure": a 36x24 mm box centered in the current view."""
        dpi_x, dpi_y = self._canvas.get_dpi()
        width_px = NEW_EXPOSURE_MM[0] * dpi_x / MM_PER_INCH
        height_px = NEW_EXPOSURE_MM[1] * dpi_y / MM_PER_INCH
        center_x, center_y = self._canvas.view_center_preview()
        self._canvas.add_exposure_px(
            (
                center_x - width_px / 2.0,
                center_y - height_px / 2.0,
                center_x + width_px / 2.0,
                center_y + height_px / 2.0,
            )
        )

    # --- per-exposure settings ------------------------------------------

    def _selected_exposure(self):
        return self._canvas.selected_exposure()

    def _update_exposure_settings(self):
        """Refresh the ALWAYS-visible settings group for the selection.

        Values live in the exposure dict (runtime state — per-exposure
        values are NEVER persisted); controls update the dict
        immediately. With no selection the group stays visible but
        insensitive and says so — settings are never hidden again
        (issue #55's "per-exposure settings invisible" complaint).
        The six software adjustments live in the reusable Adjustments
        panel (issue #73); this group keeps the CAPTURE settings.
        """
        exposure = self._selected_exposure()
        self._settings_group.set_sensitive(exposure is not None)
        self._recipe_toolbar.set_sensitive(exposure is not None)  # issue #75
        if exposure is None:
            if getattr(self, "_pipettes", None) is not None:
                self._pipettes.disarm()  # issue #80: nothing left to pick in
            self._settings_group.set_description(
                "Select an exposure (or add one) to adjust its settings."
            )
            self._adjust_panel.set_recipe(recipe.Recipe())
            self._adjust_panel.set_source_image(None)
            self._adjust_panel.set_editable(False)
            self._adjust_panel.set_description(
                "Select an exposure (or add one) to adjust its settings."
            )
            self._adjust_panel.tools["neutral"].set_default_hint(
                self._default_wb_gains
            )
            self._live.cancel()
            self._canvas.clear_overlay()
            self._save_recipe_button.set_sensitive(False)
            return

        index = self._canvas.get_selected_index()
        self._settings_group.set_description(
            f"Editing Exposure {index + 1} — adjustments are written to "
            f"NEW files at scan time; originals are never modified."
        )
        self._loading = True
        try:
            self._brightness_row.set_value(int(exposure.get("brightness") or 0))
            self._contrast_row.set_value(int(exposure.get("contrast") or 0))
            multisample = exposure.get("multisample")
            self._multisample_row.set_selected(
                MULTISAMPLE_VALUES.index(multisample)
                if multisample in MULTISAMPLE_VALUES
                else 0
            )
            multipass = exposure.get("multipass")
            self._multi_switch.set_active(multipass is not None)
            self._offset_row.set_value(
                int(multipass) if multipass is not None else self._offset_default
            )
        finally:
            self._loading = False
        self._update_multipass_controls()
        capture = exposure.get("capture_path")
        self._save_recipe_button.set_sensitive(bool(capture))
        self._recipe_row.set_subtitle(
            f"Last capture: {Path(capture).name}"
            if capture
            else "Scan this exposure to save its settings"
        )
        try:
            # The whole recipe — the six settings plus extra_ops — so a
            # curve or per-channel levels survive a reselection, a box
            # nudge or the end of a scan (issue #158).
            self._adjust_panel.set_recipe(recipe.exposure_full_recipe(exposure))
            # What the panel now shows counts as shown (#245 assumption 5).
            _note_shown(exposure, recipe.Recipe(ops=list(exposure.get("extra_ops") or ())))
        except ValueError as exc:
            self.set_status(f"These adjustment settings are invalid: {exc}")
            self._adjust_panel.set_recipe(recipe.Recipe())
        self._adjust_panel.set_source_image(self._selected_crop(exposure))
        self._adjust_panel.set_editable(True)
        self._adjust_panel.set_description(LIVE_PREVIEW_DESCRIPTION)
        self._adjust_panel.tools["neutral"].set_default_hint(
            self._default_wb_gains
        )
        self._request_live_preview()

    def _selected_crop(self, exposure):
        """The preview crop of the exposure's box (histogram + live preview).

        The SAME image for as long as the exposure, its box and the
        preview stay the same, so a pick read in the background can tell
        that its picture has not changed (issue #177).
        """
        px = exposure.get("px")
        if self._preview_image is None or px is None:
            return None
        box = tuple(int(v) for v in px)
        x0, y0, x1, y1 = box
        if x1 <= x0 or y1 <= y0:
            return None
        last = self._last_crop
        if (
            last is None
            or last[0] is not exposure
            or last[1] is not self._preview_image
            or last[2] != box
        ):
            crop = self._preview_image.crop(box)
            last = self._last_crop = (exposure, self._preview_image, box, crop)
        return last[3]

    # --- pipettes (issue #80) --------------------------------------------

    def _pipette_image(self):
        """The image the selected exposure's recipe acts on: its preview crop."""
        exposure = self._selected_exposure()
        return self._selected_crop(exposure) if exposure is not None else None

    @staticmethod
    def _crop_box(px):
        """``(x0, y0, w, h)`` of the crop a px box gives (whole px, as ``_selected_crop``)."""
        if px is None:
            return None
        x0, y0, x1, y1 = (int(v) for v in px)
        if x1 <= x0 or y1 <= y0:
            return None
        return (x0, y0, x1 - x0, y1 - y0)

    def _crop_mm(self, px):
        """``(left, top, width, height)`` in mm of the crop a px box gives, or None."""
        box = self._crop_box(px)
        if box is None:
            return None
        x0, y0, width, height = box
        dpi_x, dpi_y = self._canvas.get_dpi()
        return px_to_mm_v2((x0, y0, x0 + width, y0 + height), dpi_x, dpi_y)

    def _pipette_box(self):
        """The selected crop's place on the canvas, ``(x0, y0, w, h)`` preview px."""
        exposure = self._selected_exposure()
        if exposure is None or self._preview_image is None:
            return None
        return self._crop_box(exposure.get("px"))

    def _marker_box(self):
        """Where the selected exposure's markers are drawn (issue #80).

        Its crop box, except while that box is being moved or resized:
        then the box the drag started from. The stored points stay
        fractions of that box until the drag ends and
        ``_on_canvas_box_edited`` remaps them once, so meanwhile the
        markers stay on their spot of film instead of riding along.
        """
        box = self._pipette_box()
        held = self._canvas.box_drag_start()
        if box is not None and held is not None and held[0] == self._canvas.get_selected_index():
            return self._crop_box(held[1])
        return box

    def _on_canvas_box_edited(self, index, old_px, new_px):
        """An exposure box was moved or resized: markers stay on the film (issue #80).

        River's decision (2026-12-21): each neutral point keeps the
        spot of film it was picked from. Its fraction of the old box
        becomes a position in mm on the scanner bed, then a fraction of
        the new box (:func:`studio.pipettes.remap_points`); a point the
        new box no longer covers is removed. Nothing is re-sampled and
        the gains are NOT changed, not even when every point is removed:
        the exposure then keeps plain gains, as after ``Use as white
        balance`` outside a box. The next add, move or removal of a
        point re-fits the gains from the points left. The canvas calls
        this once per move or resize drag, at its end, never on a
        motion step.
        """
        exposures = self._canvas.exposures
        if not 0 <= index < len(exposures):
            return
        exposure = exposures[index]
        points = exposure.get("wb_points")
        if not points:
            return
        old_mm = self._crop_mm(old_px)
        new_mm = self._crop_mm(new_px)
        try:
            if old_mm is None or new_mm is None:
                raise ValueError("the box has no area")
            kept = pipettes.remap_points(points, old_mm, new_mm)
        except ValueError:
            kept = []  # a marker that cannot be placed is removed
        exposure["wb_points"] = kept or None
        if index == self._canvas.get_selected_index():
            self._update_exposure_settings()  # the point rows and markers follow
        dropped = len(points) - len(kept)
        gains = exposure.get("wb_gains")
        if dropped and gains:
            self.set_status(
                MARKERS_DROPPED_TEXT.format(count=dropped, gains=format_gains(gains))
            )

    def _select_canvas_tool(self, tool):
        """Switch the canvas tool through its toggle, so the buttons follow."""
        button = self._tool_buttons.get(tool)
        if button is not None:
            button.set_active(True)
        else:
            self._canvas.set_tool(tool)

    def _on_brightness_changed(self, row, param):
        if self._loading:
            return
        exposure = self._selected_exposure()
        if exposure is not None:
            exposure["brightness"] = int(row.get_value())

    def _on_contrast_changed(self, row, param):
        if self._loading:
            return
        exposure = self._selected_exposure()
        if exposure is not None:
            exposure["contrast"] = int(row.get_value())

    def _on_multi_toggled(self, row, param):
        if self._loading:
            return
        exposure = self._selected_exposure()
        if exposure is None:
            return
        if row.get_active():
            exposure["multipass"] = int(self._offset_row.get_value())
        else:
            exposure["multipass"] = None
        self._update_multipass_controls()

    def _on_multisample_changed(self, row, param):
        """Store the per-exposure multi-sampling choice (issue #106).

        ``Off``/``2 passes``/``4 passes``/``8 passes`` map to
        ``None``/``2``/``4``/``8`` on the exposure dict. Setting a pass
        count supersedes multi-pass (the worker hard-ignores stale
        multipass values) and greys the multi-pass controls out.
        """
        if self._loading:
            return
        exposure = self._selected_exposure()
        if exposure is None:
            return
        index = int(row.get_selected())
        exposure["multisample"] = (
            MULTISAMPLE_VALUES[index]
            if 0 <= index < len(MULTISAMPLE_VALUES)
            else None
        )
        self._update_multipass_controls()

    def _update_multipass_controls(self):
        """Multi-pass controls answer to TWO greying conditions.

        They grey out in split mode (issue #107 — multi-pass needs
        several captures) AND while the exposure multi-samples (issue
        #106 — multi-sampling supersedes multi-pass); the tooltips say
        which applies. The extra-pass offset additionally stays grey
        until multi-pass is actually switched on.
        """
        exposure = self._selected_exposure()
        multisample = (exposure or {}).get("multisample")
        split = self._split_check.get_active()
        superseded = multisample is not None
        if split:
            note = SPLIT_MULTIPASS_TOOLTIP
        elif superseded:
            note = MULTIPASS_SUPERSEDED_TOOLTIP
        else:
            note = None
        self._multi_switch.set_sensitive(not split and not superseded)
        self._multi_switch.set_tooltip_text(
            note if note is not None else self._multi_switch_original_tooltip
        )
        multipass = exposure.get("multipass") if exposure is not None else None
        self._offset_row.set_sensitive(
            (multipass is not None) and not split and not superseded
        )
        self._offset_row.set_tooltip_text(
            note if note is not None else self._offset_row_original_tooltip
        )

    def _on_offset_changed(self, row, param):
        if self._loading:
            return
        value = int(row.get_value())
        self._offset_default = value
        exposure = self._selected_exposure()
        if exposure is not None and exposure.get("multipass") is not None:
            exposure["multipass"] = value

    def _on_save_recipe(self, button):
        """Save Settings to Capture (issue #74): a NEW sidecar file.

        The file holds what the window shows: the exposure's settings and
        every other tool drawn in the Adjustments panel (e.g. a curve),
        plus the ops in the capture's existing sidecar this window never
        showed for the exposure (e.g. an Edit-pane curve, per-channel
        levels or retouch strokes). A tool the window showed is never
        brought back from the old file, so a curve or per-channel levels
        reset after the scan stay reset (issue #158), but nothing the
        window didn't show is deleted (#245 assumption 5). The toast
        names the kept tools (issue #141), and any sharpen radius,
        threshold or brightness-only kept (issue #98, PR #307 review).

        A film look that Load Settings from Capture brought in at full
        strength from this very file keeps the file's own strength while
        the user has not changed the look (issue #300), and the toast
        names it among the kept settings.
        """
        exposure = self._selected_exposure()
        capture = exposure.get("capture_path") if exposure else None
        if not capture:
            return
        name = Path(capture).name
        kept = []
        backup = None
        try:
            existing = _existing_sidecar_recipe(capture)
            # The Film Type the scan recorded stays with the capture (#92).
            kind = ((existing.source if existing else None) or {}).get(
                "kind", "unknown"
            )
            rec = recipe.exposure_to_recipe(
                exposure, source=recipe.source_from_file(capture, kind=kind)
            )
            rec = _with_panel_ops(rec, self._adjust_panel.get_recipe())
            if existing is not None:
                shown = set(exposure.get("shown_ops") or ()) | _shown_keys(rec)
                kept = _kept_labels(rec, existing, shown)
                rec = _with_kept_ops(rec, existing, shown)
                look = _loaded_look_to_keep(exposure, rec, existing)
                if look is not None:
                    rec = _with_film_look(rec, look)
                    kept.append(
                        LOOK_STRENGTH_KEPT_LABEL.format(
                            percent=_strength_percent(look["strength"])
                        )
                    )
            _sidecar, kept_as = recipe.save_sidecar_with_backup(rec, capture)
            backup = kept_as
        except (OSError, ValueError) as exc:
            self._banner.show(
                f"Settings could not be saved: {exc}",
                SETTINGS_FAILED_NEXT_STEP,
                action=SETTINGS_ACTION,
            )
            return
        self._banner.clear(SETTINGS_ACTION)
        kit.show_toast(self, _saved_message(name, kept, backup))

    def _on_load_recipe_clicked(self, button):
        """Pick a capture whose saved settings to apply (issues #74, #255)."""
        kit.choose_files(
            self,
            kit.OPEN,
            "Choose a capture with saved settings",
            self._on_load_recipe_chosen,
            filters=[kit.file_filter("TIFF captures", "*.tiff", "*.tif")],
        )

    def _on_load_recipe_chosen(self, files):
        """The file dialog's answer: the capture whose settings to apply."""
        path = files[0].get_path()
        if path:
            self.apply_saved_settings(path)

    def apply_saved_settings(self, image_path):
        """Apply ``image_path``'s sidecar to the selected exposure.

        Every tool in the sidecar replaces the exposure's settings — the
        six legacy ones and its ``extra_ops`` (e.g. a curve, issue #158)
        — so scans apply them. Tools that never travel to another image
        (``recipe_edit.NON_TRANSFERABLE_OPS``: retouch strokes, decision
        D4) are left out through ``merge_transferable_ops``, the one
        merge for a settings file (issue #165), and the toast names them.
        A film look below full strength loads at full strength, the only
        strength an exposure holds, and the toast says so (issue #300,
        River 2026-12-21: the same rule as Paste); the file's op is
        remembered in ``exposure[LOADED_LOOK_KEY]`` so a following Save
        Settings to Capture does not raise the file's strength unless the
        user changes the look. A missing or unreadable sidecar falls back
        to the default settings with a toast; it never raises (issue
        #74). The settings file is only ever read.
        """
        exposure = self._selected_exposure()
        if exposure is None:
            return
        name = Path(image_path).name
        loaded = recipe.load_sidecar(image_path)
        partial_look = None
        try:
            partial_look = _partial_film_look(loaded["recipe"])
            merged = recipe_edit.merge_transferable_ops(
                recipe.Recipe(ops=list(exposure.get("extra_ops") or ())),
                _full_strength_film_look(loaded["recipe"]).ops,
                replace_all=True,
            )
            values = recipe.recipe_to_exposure(_legacy_exposure_recipe(merged))
            extra_ops = recipe.exposure_extra_ops(merged)
        except ValueError as exc:
            loaded = {"status": "corrupt", "message": str(exc)}
            values = dict(recipe.EXPOSURE_DEFAULTS)
            extra_ops = []
            partial_look = None
        dropped_points = 0
        if _is_own_sidecar(exposure, loaded):
            # Issue #80: merge_transferable_ops drops the neutral op's
            # points (recipe_edit.NON_TRANSFERABLE_PARAMS), but the
            # exposure's OWN capture brings its markers back, on the
            # spot of film they were picked from (issue #318).
            for op in loaded["recipe"].ops:
                if op["op"] == "neutral":
                    points = op.get("points") or []
                    kept = _own_points_in_box(op, exposure.get("mm"))
                    values["wb_points"] = kept or None
                    dropped_points = len(points) - len(kept)
        else:
            # Issue #80: neutral points mark spots in ONE image
            # (recipe_edit.NON_TRANSFERABLE_PARAMS), so another
            # capture's settings bring their white-balance gains only.
            values["wb_points"] = None
        exposure.update(values)
        exposure["extra_ops"] = extra_ops
        if partial_look is not None:
            exposure[LOADED_LOOK_KEY] = partial_look
        else:
            exposure.pop(LOADED_LOOK_KEY, None)
        _note_shown(exposure, recipe.Recipe(ops=list(extra_ops)))
        self._update_exposure_settings()
        gains = exposure.get("wb_gains")
        if dropped_points and gains:
            # Issue #318: the same note as a box drag that drops markers.
            self.set_status(
                MARKERS_DROPPED_TEXT.format(count=dropped_points, gains=format_gains(gains))
            )
        if loaded["status"] == "loaded":
            parts = [SETTINGS_LOADED.format(name=name)]
            dropped = _dropped_tool_labels(
                recipe.Recipe(
                    ops=[
                        op
                        for op in loaded["recipe"].ops
                        if op["op"] in recipe_edit.NON_TRANSFERABLE_OPS
                    ]
                )
            )
            if dropped:
                parts.append(LOADED_LEFT_OUT_PART.format(tools=", ".join(dropped)))
            if partial_look is not None:
                parts.append(
                    LOADED_LOOK_FULL_PART.format(
                        profile=_look_name(partial_look),
                        percent=_strength_percent(partial_look["strength"]),
                    )
                )
            kit.show_toast(self, " — ".join(parts))
        elif loaded["status"] == "missing":
            kit.show_toast(self, f"No saved settings for {name} — using defaults")
        else:
            kit.show_toast(self, recipe.unreadable_note(loaded["status"], name, then="using"))

    # --- live preview (issue #73) ----------------------------------------

    def _on_adjustments_changed(self, panel):
        """Write the panel's whole recipe into the selected exposure.

        The six legacy settings go to their own keys and everything else
        (a curve, per-channel levels, …) to ``extra_ops`` (issue #158),
        so the exposure holds what the live preview shows and scans
        apply all of it. A NEW list each time: a Test Scan snapshot
        (a shallow copy) never sees a later edit.
        """
        exposure = self._selected_exposure()
        if exposure is None:
            return
        panel_recipe = panel.get_recipe()
        previous_look = exposure.get("profile")
        exposure.update(
            recipe.exposure_settings_from_recipe(_legacy_exposure_recipe(panel_recipe))
        )
        if exposure.get("profile") != previous_look:
            # The user changed the look: a later save writes it as shown (#300).
            exposure.pop(LOADED_LOOK_KEY, None)
        exposure["extra_ops"] = recipe.exposure_extra_ops(panel_recipe)
        _note_shown(exposure, panel_recipe)
        self._request_live_preview()

    def _on_toolbar_set_recipe(self, new_recipe):
        """A paste/preset from the RecipeToolbar (issue #75).

        The panel's ``set_recipe`` never emits, so the exposure update
        and the live-preview request are made explicitly — the same
        path the panel's own edits take, so the exposure, the live
        preview and the saved settings all follow.

        An exposure only holds a film look at full strength, so a pasted
        look at partial strength is shown at full strength here, as it
        always was: the panel's Film look tool now keeps the strength it
        is given (issue #202), and the exposure write-back would refuse it.
        A paste replaces whatever look Load Settings from Capture brought
        in, so a later save writes the pasted look as shown (issue #300).
        """
        exposure = self._selected_exposure()
        if exposure is not None:
            exposure.pop(LOADED_LOOK_KEY, None)
        self._adjust_panel.set_recipe(_full_strength_film_look(new_recipe))
        self._on_adjustments_changed(self._adjust_panel)

    def _request_live_preview(self):
        exposure = self._selected_exposure()
        if exposure is None or self._preview_image is None:
            self._live.cancel()
            self._canvas.clear_overlay()
            return
        box = tuple(float(v) for v in exposure["px"])
        if box != self._live_box:
            self._canvas.clear_overlay()   # never show a result in the wrong place
        self._live_box = box
        panel_recipe = self._adjust_panel.get_recipe()
        # The affected-area mask or clipping marks are drawn by the worker
        # with the render, never on the GTK thread (issue #295).
        self._live.request(
            self._selected_crop(exposure),
            panel_recipe,
            view=self._adjust_panel.live_view(panel_recipe),
        )

    def _on_live_result(self, image, shown=None):
        if image is None or self._live_box is None:
            self._canvas.clear_overlay()
        else:
            shown = self._adjust_panel.decorate_live_result(image, shown)
            self._canvas.set_overlay(pil_to_texture(shown), self._live_box)

    def _on_live_error(self, message):
        self._canvas.clear_overlay()
        self.set_status(LIVE_PREVIEW_FAILED.format(message=message))

    # --- pick tool / readout --------------------------------------------

    def _sample_pixel(self, px_x, px_y):
        """RGB tuple under the preview-px point, or None outside."""
        if self._preview_image is None:
            return None
        width, height = self._preview_image.size
        x, y = int(px_x), int(px_y)
        if not (0 <= x < width and 0 <= y < height):
            return None
        pixel = self._preview_image.getpixel((x, y))
        return tuple(int(value) for value in pixel[:3])

    def _update_readout(self, px_x, px_y):
        sample = self._sample_pixel(px_x, px_y)
        dpi_x, dpi_y = self._canvas.get_dpi()
        mm_x = float(px_x) * MM_PER_INCH / float(dpi_x)
        mm_y = float(px_y) * MM_PER_INCH / float(dpi_y)
        if sample is None:
            self._readout_label.set_text("—")
            return
        r, g, b = sample
        self._readout_label.set_text(
            f"RGB({r}, {g}, {b}) at ({mm_x:.1f} mm, {mm_y:.1f} mm)"
        )

    def _on_canvas_motion(self, px_x, px_y):
        self._update_readout(px_x, px_y)

    def _on_pick(self, px_x, px_y):
        """Pick tool click: readout + "Use as white balance" (issue #55)."""
        sample = self._sample_pixel(px_x, px_y)
        self._update_readout(px_x, px_y)
        if sample is None:
            self._picked = None
            self._picked_at = None
            self._use_wb_button.set_sensitive(False)
            self.set_status("No preview pixel under that click.")
            return
        self._picked = sample
        self._picked_at = (float(px_x), float(px_y))
        self._use_wb_button.set_sensitive(True)
        r, g, b = sample
        self.set_status(
            f"Picked RGB({r}, {g}, {b}) — click \"Use as white balance\" "
            f"to store gains on the selected exposure."
        )

    def _on_use_wb(self, button):
        """Store white balance from the last pick (issues #55, #80).

        Inside the selected exposure's box the pick REPLACES every
        neutral point with this one (a numbered marker): the pixel is
        re-read from the crop as the white-balance step sees it (after
        defect repair and a negative conversion), and one point gives
        exactly ``adjust.white_balance_gains`` of it — the picked
        pixel's own gains whenever no op runs before white balance. When
        one does, the pixel is read in the background and the gains are
        stored when that is done (issue #177). Outside the box it stores
        plain gains with no marker, from the picked preview pixel after
        the exposure's negative conversion, if it has one. With no
        selection the picked pixel's gains become the default for new
        exposures.
        """
        if self._picked is None:
            return
        exposure = self._selected_exposure()
        converted = exposure is not None and self._adjust_panel.is_conversion_on()
        try:
            if not converted:
                # The picked pixel is what white balance sees: refuse one
                # it cannot use before anything changes.
                adjust.white_balance_gains(self._picked)
            if exposure is None:
                self._store_default_wb(adjust.white_balance_gains(self._picked))
                return
            if self._picked_at is not None and self._pipettes.pick_neutral_point(
                *self._picked_at,
                apply=self._store_wb_point,
                failed=self._on_wb_pick_failed,
                radius=0,
            ):
                return
            colour = pipettes.convert_colour(self._picked, self._adjust_panel.get_recipe())
            gains = adjust.white_balance_gains(colour)
        except ValueError as exc:
            self._on_wb_pick_failed(str(exc))
            return
        # Emits "changed" ONCE: the window writes the gains to the
        # exposure and requests a live render (#73).
        self._adjust_panel.tools["neutral"].set_gains(gains)
        self._report_wb_stored(gains)

    def _store_wb_point(self, point):
        """The picked spot as white balance sees it: the exposure's one neutral point."""
        neutral = self._adjust_panel.tools["neutral"]
        neutral.replace_points([point])  # emits "changed" ONCE
        self._report_wb_stored(neutral.get_op()["gains"])

    def _store_default_wb(self, gains):
        """No selection: a window-level default for NEW exposures (issue #55)."""
        self._default_wb_gains = gains
        self._canvas.default_wb_gains = gains
        self._adjust_panel.tools["neutral"].set_default_hint(gains)
        self._report_wb_stored(gains, "the window default for new exposures")

    def _report_wb_stored(self, gains, where=None):
        if where is None:
            where = f"Exposure {self._canvas.get_selected_index() + 1}"
        self.set_status(
            f"White-balance gains ({format_gains(gains)}) stored on {where}."
        )

    def _on_wb_pick_failed(self, message):
        """The pick cannot be used: an error, or None when its picture changed."""
        if message is None:
            self.set_status(STALE_TEXT)
        else:
            self.set_status(f"Could not compute white balance: {message}")

    # --- Test Scan -------------------------------------------------------

    def _on_test_scan(self, button):
        """Scan ONLY the selected exposure's box at its current settings."""
        exposure = self._selected_exposure()
        if exposure is None:
            self.set_status("Select an exposure to test-scan.")
            return
        if self.is_busy():
            self.set_status(
                "The scanner is busy — stop the running scan first."
            )
            return

        config = dict(self._scan_config)
        bounds = _source_bounds(config["source"])
        mm = mm_to_scan_area_v2(exposure.get("mm"), bounds)
        brightness = int(exposure.get("brightness") or 0)
        contrast = int(exposure.get("contrast") or 0)
        snapshot = dict(exposure)

        # One scanner user at a time (issue #183): Test Scan holds
        # ``jobs.SCANNER_LOCK`` like every other scan, so it never runs
        # alongside a Queue Scan Jobs run (which ``is_busy()`` cannot
        # see). Its worker releases the lock when the scan ends, however
        # it ends.
        if not jobs.SCANNER_LOCK.acquire(blocking=False):
            self.set_status(jobs.SCANNER_BUSY_ERROR)
            return
        try:
            self._test_running = True
            self._banner.clear(TEST_SCAN_ACTION)  # a new try
            self._set_session_ui(True)
            scanning = (
                f"Test-scanning Exposure "
                f"{self._canvas.get_selected_index() + 1}…"
            )
            self.set_status(scanning)
            kit.report_activity(
                self, TEST_SCAN_ACTION, kit.ACTIVITY_SCANNER, scanning, True
            )
            kit.show_toast(self, "Test scan started")
            threading.Thread(
                target=self._test_scan_worker,
                args=(snapshot, mm, brightness, contrast, config),
                daemon=True,
            ).start()
        except Exception as exc:
            # The worker never started, so nothing else would free the
            # scanner: release it here and leave the window usable.
            jobs.SCANNER_LOCK.release()
            self._test_scan_failed(str(exc) or type(exc).__name__)

    def _test_scan_worker(self, exposure, mm, brightness, contrast, config):
        try:
            capture = Path(str(TEST_SCAN_CAPTURE))
            capture.parent.mkdir(parents=True, exist_ok=True)
            acquire.scan_frame(
                str(capture),
                mm,
                brightness,
                contrast=contrast,
                resolution=config["resolution"],
                source=config["source"],
                film_type=config["film_type"],
            )
            with Image.open(capture) as im:
                im.load()
                adjusted, steps = apply_exposure_adjustments(im, exposure)
            if steps:
                result_path = Path(str(TEST_SCAN_RESULT))
                adjusted.save(result_path, format="TIFF")
            else:
                result_path = capture
            done = (
                self._test_scan_done,
                str(result_path), steps, brightness, contrast,
            )
        except Exception as exc:
            done = (self._test_scan_failed, str(exc))
        finally:
            jobs.SCANNER_LOCK.release()  # taken by _on_test_scan (issue #183)
        # The window hears the test scan ended only once the scanner is
        # free (issue #183).
        GLib.idle_add(*done)

    def _test_scan_done(self, result_path, steps, brightness, contrast):
        self._test_running = False
        self._set_session_ui(False)
        kit.report_activity(self, TEST_SCAN_ACTION, kit.ACTIVITY_SCANNER, "", False)
        adjustments = ", ".join(steps) if steps else "none"
        self.set_status(f"Test scan ready: {result_path}")
        kit.show_toast(self, "Test scan ready")

        window = Adw.Window(title="Test Scan — Lumenosity")
        window.set_default_size(900, 700)
        window.set_transient_for(self)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        box.set_margin_top(12)
        box.set_margin_bottom(12)
        box.set_margin_start(12)
        box.set_margin_end(12)

        picture_scroll = Gtk.ScrolledWindow()
        picture_scroll.set_policy(
            Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC
        )
        picture_scroll.set_vexpand(True)
        picture_scroll.set_child(Gtk.Picture.new_for_filename(result_path))
        box.append(picture_scroll)

        settings_label = Gtk.Label(
            label=(
                f"brightness {brightness:+d}, contrast {contrast:+d} — "
                f"software adjustments: {adjustments}"
            )
        )
        settings_label.set_halign(Gtk.Align.START)
        box.append(settings_label)

        note_label = Gtk.Label(
            label=(
                "Originals are never modified — this test file is a "
                "disposable copy in ~/.cache/densilume/."
            )
        )
        note_label.set_halign(Gtk.Align.START)
        note_label.add_css_class("dim-label")
        box.append(note_label)

        window.set_content(box)
        window.present()
        self._test_window = window

    def _test_scan_failed(self, message):
        self._test_running = False
        self._set_session_ui(False)
        kit.report_activity(self, TEST_SCAN_ACTION, kit.ACTIVITY_SCANNER, "", False)
        self.set_status("")
        self._banner.show(
            f"Test scan failed: {message}",
            SCAN_FAILED_NEXT_STEP,
            action=TEST_SCAN_ACTION,
        )

    # --- Scan Selected Exposures (issue #46 flow, moved here in #55) -----

    def _on_split_toggled(self, check):
        """Toggle "Scan once, split into exposures" (issue #107).

        While the option is on, the per-exposure brightness, contrast,
        multi-pass and multi-sampling controls are insensitive and
        explain why: they are scanner capture settings (or need several
        captures) and cannot apply to one shared capture. Turning the
        option off restores the controls and their tooltips exactly.
        The worker path additionally hard-ignores stale values in split
        mode (capture 0/0, single pass).
        """
        split = bool(check.get_active())
        for widget, (original, note) in self._capture_control_tooltips.items():
            widget.set_sensitive(not split)
            widget.set_tooltip_text(note if split else original)
        # The multi-pass controls answer to split mode AND to
        # multi-sampling superseding them (issues #107/#106) — composed
        # here so a stale multipass value can never re-enable them.
        self._update_multipass_controls()

    def _on_scan_exposures(self, button):
        """Scan every ticked exposure to its own file."""
        selected = self._checked_exposures()
        if selected is None:
            return
        self._begin_exposure_session(selected, post=None)

    def _on_scan_archive(self, button):
        """Scan & Archive (issue #105): scan, optionally convert, archive.

        Runs the same per-exposure scan flow, then — per finished scan
        — optionally converts with the engine chosen in "Convert with:"
        (results into ``converted/``) and archives the scan plus its
        converted positive (when one exists) into ``archive/``. A
        convert or archive failure never loses the scans: it lands in
        the session's errors and the rest continues.
        """
        selected = self._checked_exposures()
        if selected is None:
            return
        index = int(self._engine_dropdown.get_selected())
        adapter = None
        if 1 <= index <= len(self._engine_adapters):
            adapter = self._engine_adapters[index - 1]
        self._begin_exposure_session(selected, post={"adapter": adapter})

    def _checked_exposures(self):
        """The ticked (index, exposure) pairs, or None + honest status."""
        if self.is_busy():
            self.set_status(
                "The scanner is busy — stop the running scan first."
            )
            return None
        selected = [
            (index, exposure)
            for index, exposure in enumerate(self._canvas.exposures)
            if exposure.get("checked")
        ]
        if not selected:
            self.set_status(
                "No exposures selected — tick at least one exposure (or "
                "draw boxes by hand) before scanning."
            )
            return None
        return selected

    def _begin_exposure_session(self, selected, post=None):
        """Start the exposure worker for ``selected`` (post optional)."""
        output = Path(
            self._scan_config.get("output_path")
            or "/tmp/lumenosity_scan.tiff"
        )
        batch_name = sanitize_batch_name(
            self._scan_config.get("batch_name") or ""
        )
        if batch_name:
            # Named batch (issue #105): everything lands in a folder
            # named after the batch, next to the chosen output path.
            out_dir = str(output.parent / batch_name)
        else:
            out_dir = str(output.parent)
        stem = output.stem
        depth_id = self._scan_config.get("depth_id") or "8"
        resolution = int(self._scan_config.get("resolution") or 400)
        source = self._scan_config.get("source") or "Flatbed"
        film_type = self._scan_config.get("film_type")

        self._session_running = True
        self._banner.clear(SESSION_ACTION)  # a new try: its last error is over
        self._stop_requested = False
        self._set_session_ui(True)
        self._start_progress()
        split = bool(self._split_check.get_active())
        if split:
            started = (
                f"Scanning once — splitting into {len(selected)} files"
                + (" and archiving" if post is not None else "")
            )
        elif post is None:
            started = f"Scanning {len(selected)} exposures — one file each"
        else:
            started = f"Scanning and archiving {len(selected)} exposures"
        kit.show_toast(self, started)
        # The status bar's jobs line says the same while it runs (#257).
        kit.report_activity(self, SESSION_ACTION, kit.ACTIVITY_SCANNER, started, True)

        threading.Thread(
            target=(
                self._split_exposure_worker if split else self._exposure_worker
            ),
            args=(
                selected, out_dir, stem, depth_id,
                resolution, source, film_type, _source_bounds(source),
                batch_name, post,
            ),
            daemon=True,
        ).start()

    def _exposure_worker(
        self, selected, out_dir, stem, depth_id, resolution, source,
        film_type, bounds, batch_name="", post=None,
    ):
        """Background thread: one ``studio.jobs.run_exposure`` per item.

        The per-exposure body (capture per pass, multi-pass merge,
        multi-sampling, software adjustments and depth conversion)
        moved to :mod:`studio.jobs` (issue #103) so the job manager can
        reuse it. This worker keeps the session: the naming seam
        (issue #105 batches or ``{stem}_exposureNN``), the honest stop
        between items (the scan in progress finishes, the stop lands
        between items), the per-exposure records, and — for
        Scan & Archive (issue #105) — the ``post`` step. One
        exposure's failure is recorded and the rest continue.

        The scanner is a SESSION lock (issue #103): the whole loop
        holds ``jobs.SCANNER_LOCK``, gaps between exposures included,
        exactly as ``jobs.run_jobs`` holds it for a batch — so no other
        scan slips in mid-session. A session that finds it held scans
        NOTHING and every item reports ``jobs.SCANNER_BUSY_ERROR``.

        Issue: https://github.com/NRC2021/densilume/issues/55
        Issue: https://github.com/NRC2021/densilume/issues/103
        """
        outputs = []
        output_nns = []
        errors = []
        settings_used = []
        multisample_reports = []
        captures = []
        stopped = False
        multipass_used = False
        total = len(selected)

        # Session lock (issue #103): held for the WHOLE loop — the
        # gaps between exposures included — so a concurrent scan cannot
        # slip in mid-session. Taken before the first item and released
        # after the last one (the post step touches no scanner).
        acquired = jobs.SCANNER_LOCK.acquire(blocking=False)
        session_error = None
        try:
            if batch_name:
                Path(out_dir).mkdir(parents=True, exist_ok=True)
                if acquired:
                    # Never restart at 001 over files already there
                    # (#193); in the worker, so a failure reaches the
                    # session status instead of the click handler.
                    self._seed_batch_counter(batch_name, out_dir)
            next_index = 1
            for nn, (_index, exposure) in enumerate(selected, start=1):
                if self._stop_requested:
                    stopped = True
                    break
                if acquired:
                    if batch_name:
                        # Named batch (issue #105): one persistent index
                        # per exposure, reserved at write time.
                        base = batch_base_name(
                            batch_name, self._reserve_batch_index(batch_name)
                        )
                    else:
                        # Never assume 01 is free: an earlier session
                        # into this folder may own it (issue #193).
                        next_index = jobs._first_free_exposure_index(
                            out_dir, stem, next_index
                        )
                        base = f"{stem}_exposure{next_index:02d}"
                        next_index += 1
                    result = jobs._run_exposure(
                        exposure,
                        out_dir,
                        base,
                        {
                            "depth": depth_id,
                            "resolution": resolution,
                            "source": source,
                            "film_type": film_type,
                            "index": nn,
                            "total": total,
                        },
                        lambda: self._stop_requested,
                        lambda text: GLib.idle_add(self.set_status, text),
                    )
                else:
                    # Another session holds the scanner: this session
                    # scans NOTHING and every item reports the same
                    # honest busy error.
                    result = jobs.busy_result()
                if result.get("stopped"):
                    stopped = True
                    break
                if result.get("capture"):
                    captures.append((exposure, result["capture"]))
                if result.get("multisample") is not None:
                    multisample_reports.append(result["multisample"])
                if result.get("multipass"):
                    multipass_used = True
                if result.get("sidecar_error"):
                    errors.append((nn, result["sidecar_error"]))
                if result.get("error"):
                    errors.append((nn, result["error"]))
                if result.get("ok"):
                    outputs.append(result["files"][0])
                    output_nns.append(nn)
                    settings_used.append(result["summary"])
        except Exception as exc:  # session-level safety net
            session_error = str(exc)
        finally:
            if acquired:
                jobs.SCANNER_LOCK.release()

        if session_error is not None:
            # Reported only now, with the scanner already free (#183).
            GLib.idle_add(
                self._exposure_session_done,
                outputs,
                errors,
                {
                    "stopped": stopped,
                    "total": total,
                    "depth_id": depth_id,
                    "multipass_used": multipass_used,
                    "multisample": multisample_reports,
                    "settings_used": settings_used,
                    "captures": captures,
                    "session_error": session_error,
                    "post": None,
                },
            )
            return

        # Scan & Archive (issue #105): convert (optional) + archive
        # each finished scan. Failures never lose the scans — they are
        # recorded in errors and the rest continues.
        post_info = None
        if post is not None and outputs:
            post_info = self._archive_scans(
                output_nns, outputs, post, out_dir, errors
            )

        GLib.idle_add(
            self._exposure_session_done,
            outputs,
            errors,
            {
                "stopped": stopped,
                "total": total,
                "depth_id": depth_id,
                "multipass_used": multipass_used,
                "multisample": multisample_reports,
                "settings_used": settings_used,
                "captures": captures,
                "session_error": None,
                "post": post_info,
            },
        )

    def _split_exposure_worker(
        self, selected, out_dir, stem, depth_id, resolution, source,
        film_type, bounds, batch_name="", post=None,
    ):
        """Background thread: ONE capture, cropped per exposure (#107).

        "Scan once, split into exposures": exactly ONE
        ``acquire.scan_frame`` call covers the union bounding box of
        the ticked exposures' mm boxes (each clamped to the source
        bounds exactly like the per-exposure path) at the session's
        resolution/source/film type, with brightness 0 and contrast 0
        — per-exposure scanner settings cannot vary within one
        capture, and multi-pass and multi-sampling (issue #106) need
        several captures, so neither applies here (stale values are
        hard-ignored). The capture is
        KEPT as ``<first base>_splitsource.tiff`` next to the outputs
        (originals are sacred) and cropped READ-ONLY via
        ``framedetect.extract_frame`` into each exposure's normal
        output name — the SAME naming seam as the per-exposure path
        (issue #105 batch indices or ``{stem}_exposureNN``, with the
        ``_capture8`` convention when depth != "8"). The per-exposure
        software adjustments, ``_adjusted`` file and depth conversion
        then run unchanged. ``post`` (Scan & Archive) archives the
        crops exactly as before.

        Stop is honest: before the capture starts it ends the session
        with nothing scanned; once the capture exists every crop is
        produced from it (crops are free) and the status says the
        capture completed and was split into N files.

        The scanner is a SESSION lock here too (issues #103 and #183):
        the worker holds ``jobs.SCANNER_LOCK`` exactly as
        :meth:`_exposure_worker` does, so a Queue Scan Jobs run cannot
        scan alongside the capture. A session that finds it held scans
        NOTHING and every ticked exposure reports
        ``jobs.SCANNER_BUSY_ERROR``.
        """
        outputs = []
        output_nns = []
        errors = []
        settings_used = []
        captures = []
        stopped = False
        total = len(selected)
        split_info = {
            "split": True,
            "crops": 0,
            "split_stopped_during_capture": False,
        }

        # Session lock (issue #183): taken before the capture, released
        # once the crops are made (the post step touches no scanner).
        acquired = jobs.SCANNER_LOCK.acquire(blocking=False)
        session_error = None
        try:
            if self._stop_requested:
                # Stop before the capture starts: nothing is scanned.
                stopped = True
            elif not acquired:
                # Another scan holds the scanner: scan NOTHING, and
                # report the same honest busy error for every exposure.
                errors.extend(
                    (nn, jobs.SCANNER_BUSY_ERROR) for nn in range(1, total + 1)
                )
            else:
                if batch_name:
                    Path(out_dir).mkdir(parents=True, exist_ok=True)

                # Union bounding box of the ticked exposures' mm
                # boxes, each clamped to the source bounds by the
                # same seam the per-exposure path uses.
                clamped = [
                    mm_to_scan_area_v2(exposure.get("mm"), bounds)
                    for _index, exposure in selected
                ]
                left = min(box[0] for box in clamped)
                top = min(box[1] for box in clamped)
                right = max(box[0] + box[2] for box in clamped)
                bottom = max(box[1] + box[3] for box in clamped)
                union_mm = (left, top, right - left, bottom - top)

                if self._stop_requested:
                    stopped = True
                else:
                    # The kept capture carries the naming base
                    # reserved for the FIRST exposure of the session.
                    # Never an earlier session's name (issue #193): the
                    # first free number, then onward from there.
                    next_index = 1
                    if batch_name:
                        # Never restart at 001 over files already there
                        # (#193); a failure lands in the session status.
                        self._seed_batch_counter(batch_name, out_dir)
                        first_base = batch_base_name(
                            batch_name, self._reserve_batch_index(batch_name)
                        )
                    else:
                        next_index = jobs._first_free_exposure_index(
                            out_dir, stem, 1
                        )
                        first_base = f"{stem}_exposure{next_index:02d}"
                        next_index += 1
                    split_path = os.path.join(
                        out_dir, f"{first_base}_splitsource.tiff"
                    )

                    GLib.idle_add(
                        self.set_status,
                        f"Scanning once over the {total} ticked "
                        "exposure(s)…",
                    )
                    # Exactly ONE capture for the whole session; its
                    # start time is each crop's scan time (issue #116).
                    captured_at = metadata.now_utc()
                    acquire.scan_frame(
                        split_path,
                        union_mm,
                        0,
                        contrast=0,
                        resolution=resolution,
                        source=source,
                        film_type=film_type,
                    )
                    split_info["split_stopped_during_capture"] = bool(
                        self._stop_requested
                    )

                    # The kept capture is an intermediate: each crop
                    # carries the scan time, so it keeps no record.
                    metadata.discard_record(split_path)
                    with Image.open(split_path) as capture:
                        capture_width, capture_height = capture.size

                    for nn, ((_index, exposure), mm) in enumerate(
                        zip(selected, clamped), start=1
                    ):
                        # The existing naming seam; the first crop
                        # takes the capture's base.
                        if nn == 1:
                            base = first_base
                        elif batch_name:
                            base = batch_base_name(
                                batch_name,
                                self._reserve_batch_index(batch_name),
                            )
                        else:
                            next_index = jobs._first_free_exposure_index(
                                out_dir, stem, next_index
                            )
                            base = f"{stem}_exposure{next_index:02d}"
                            next_index += 1
                        final_path = os.path.join(out_dir, f"{base}.tiff")
                        if depth_id != "8":
                            target_path = os.path.join(
                                out_dir, f"{base}_capture8.tiff"
                            )
                        else:
                            target_path = final_path

                        try:
                            x0, y0, x1, y1 = framedetect.mm_box_to_px(
                                mm, (union_mm[0], union_mm[1]), resolution
                            )
                            box = {
                                "x0": max(0, min(x0, capture_width)),
                                "y0": max(0, min(y0, capture_height)),
                                "x1": max(0, min(x1, capture_width)),
                                "y1": max(0, min(y1, capture_height)),
                            }
                            crop = framedetect.extract_frame(
                                split_path, box, target_path
                            )
                            if not crop.get("success"):
                                errors.append(
                                    (nn, f"crop failed: {crop.get('error')}")
                                )
                                continue
                            split_info["crops"] += 1
                            metadata.record_capture_time(target_path, captured_at)

                            # Software adjustments (issue #55) — NEW
                            # file, the crop is never modified.
                            adjusted_path = None
                            steps = []
                            with Image.open(target_path) as im:
                                im.load()
                                adjusted_image, steps = (
                                    apply_exposure_adjustments(im, exposure)
                                )
                            if steps:
                                adjusted_path = os.path.join(
                                    out_dir, f"{base}_adjusted.tiff"
                                )
                            _sidecar, sidecar_error = write_adjusted_outputs(
                                exposure,
                                target_path,
                                adjusted_image,
                                adjusted_path
                                or os.path.join(out_dir, f"{base}_adjusted.tiff"),
                                steps,
                                source_kind=recipe.source_kind_for_film_type(
                                    film_type
                                ),
                            )
                            if sidecar_error:
                                errors.append((nn, sidecar_error))
                            captures.append((exposure, target_path))
                            pipeline_input = adjusted_path or target_path

                            if depth_id != "8":
                                conversion = depth.convert_depth(
                                    pipeline_input, final_path, depth_id
                                )
                                if not conversion.get("success"):
                                    errors.append(
                                        (
                                            nn,
                                            f"depth conversion failed: "
                                            f"{conversion.get('error')} — "
                                            f"the 8-bit capture is preserved "
                                            f"at {target_path}",
                                        )
                                    )
                                    continue

                            if depth_id != "8":
                                outputs.append(final_path)
                            else:
                                outputs.append(pipeline_input)
                            output_nns.append(nn)
                            summary = (
                                f"exposure {nn}: cropped from the single "
                                "capture (scanner brightness/contrast and "
                                "multi-pass not applied)"
                            )
                            if steps:
                                summary += ", adjustments: " + ", ".join(steps)
                            settings_used.append(summary)
                        except Exception as exc:  # one failure never stops the rest
                            errors.append((nn, str(exc)))
        except Exception as exc:  # session-level safety net
            session_error = str(exc)
        finally:
            if acquired:
                jobs.SCANNER_LOCK.release()

        if session_error is not None:
            # Reported only now, with the scanner already free (#183).
            GLib.idle_add(
                self._exposure_session_done,
                outputs,
                errors,
                {
                    "stopped": stopped,
                    "total": total,
                    "depth_id": depth_id,
                    "multipass_used": False,
                    "settings_used": settings_used,
                    "captures": captures,
                    "session_error": session_error,
                    "post": None,
                    **split_info,
                },
            )
            return

        # Scan & Archive (issue #105): identical post-step on the crops.
        post_info = None
        if post is not None and outputs:
            post_info = self._archive_scans(
                output_nns, outputs, post, out_dir, errors
            )

        GLib.idle_add(
            self._exposure_session_done,
            outputs,
            errors,
            {
                "stopped": stopped,
                "total": total,
                "depth_id": depth_id,
                "multipass_used": False,
                "settings_used": settings_used,
                "captures": captures,
                "session_error": None,
                "post": post_info,
                **split_info,
            },
        )

    def _seed_batch_counter(self, batch, out_dir):
        """Move ``batch``'s counter past what ``out_dir`` holds (#193).

        Called once per session, in the worker thread inside its error
        handling, before the first index is reserved: the counter jumps
        to the highest ``<batch>_NNN`` already in the folder, exactly as
        ``jobs.run_jobs`` seeds its own. A folder Scan Jobs filled (Scan
        Jobs keeps its own count), or one left from before the settings
        were reset, is never overwritten. The counter never moves
        backwards.
        """
        jobs.seed_batch_counter(
            self._settings if self._settings is not None else self._batch_counters,
            batch,
            out_dir,
        )

    def _reserve_batch_index(self, batch) -> int:
        """One index per exposure for a named batch (issue #105).

        Persisted through the settings store so numbering continues
        across scans and app sessions; without settings it falls back
        to the same single counter implementation in memory. The
        session seeds it from the folder first (``_seed_batch_counter``).
        """
        if self._settings is not None:
            return self._settings.reserve_batch_index(batch)
        return reserve_batch_index(self._batch_counters, batch)

    def _archive_scans(self, output_nns, outputs, post, out_dir, errors):
        """Scan & Archive post-step (issue #105) — worker thread only.

        Per finished scan: optionally convert with the engine chosen
        in "Convert with:" (``run_with_recovery``; results into a fresh
        ``converted/<engine>/`` folder per scan — ``<engine>``, then
        ``<engine>-2``, … as Convert names them, issues #212 and #287 —
        because some engines always write the same file name), then
        ``export_scan`` into a fresh
        ``archive/<scan base>/`` folder — one archive folder per scan
        so repeated runs never overwrite each other (the Export pane's
        promise). With no engine (or a failed conversion) only the
        original is archived and the manifest records no positive.
        Every failure is appended to ``errors``; the scans themselves
        stay untouched on disk.
        """
        adapter = (post or {}).get("adapter")
        converted_dir = os.path.join(out_dir, "converted")
        archive_root = os.path.join(out_dir, "archive")
        archived = 0
        converted = 0
        for nn, scan_path in zip(output_nns, outputs):
            positive = None
            adapter_results = {}
            if adapter is not None:
                try:
                    # A fresh folder per scan (<engine>, <engine>-2, …):
                    # minilab and Negative Vibes always write the same
                    # file name, so a shared folder let the next scan
                    # overwrite this one's positive (issue #287). Made
                    # inside the try, so a folder that can't be created
                    # is this scan's error and the session goes on.
                    run_dir = new_output_dir(converted_dir, adapter.name)
                    result = run_with_recovery(adapter, scan_path, run_dir)
                    adapter_results[adapter.name] = result
                    if result.exit_code == 0 and result.outputs:
                        positive = result.outputs[0]
                        converted += 1
                    else:
                        errors.append(
                            (
                                nn,
                                f"conversion with {adapter.name} failed: "
                                + (
                                    "; ".join(result.warnings)
                                    or f"exit code {result.exit_code}"
                                ),
                            )
                        )
                except Exception as exc:
                    errors.append(
                        (nn, f"conversion with {adapter.name} failed: {exc}")
                    )
            try:
                result = export_scan(
                    original_path=scan_path,
                    selected_output_path=positive,
                    output_dir=os.path.join(
                        archive_root, Path(scan_path).stem
                    ),
                    adapter_results=adapter_results,
                )
                if result.get("success"):
                    archived += 1
                else:
                    errors.append(
                        (
                            nn,
                            "archive failed: "
                            + "; ".join(
                                result.get("errors") or ["unknown error"]
                            ),
                        )
                    )
            except Exception as exc:
                errors.append((nn, f"archive failed: {exc}"))
        return {
            "engine": adapter.name if adapter is not None else None,
            "converted": converted,
            "archived": archived,
            "converted_dir": converted_dir,
            "archive_root": archive_root,
        }

    def _exposure_session_done(self, outputs, errors, info):
        """Idle callback: the session ended — honest summary + routing."""
        self._session_running = False
        self._stop_progress()
        self._set_session_ui(False)
        kit.report_activity(self, SESSION_ACTION, kit.ACTIVITY_SCANNER, "", False)

        for exposure, capture in info.get("captures") or ():
            exposure["capture_path"] = capture  # for Save Settings (issue #74)
        self._update_exposure_settings()

        depth_id = info.get("depth_id") or "8"
        stopped = bool(info.get("stopped"))
        total = int(info.get("total") or 0)

        parts = []
        if outputs:
            if len(outputs) == 1:
                parts.append(f"1 exposure scanned to {outputs[0]}")
            else:
                directory = os.path.dirname(str(outputs[0])) or "."
                parts.append(f"{len(outputs)} exposures scanned to {directory}")
            settings_used = info.get("settings_used") or []
            if settings_used:
                parts.append("settings used — " + "; ".join(settings_used))
            if info.get("split"):
                crops = int(info.get("crops") or 0)
                if info.get("split_stopped_during_capture"):
                    parts.append(
                        f"the capture completed and was split into {crops} "
                        "files"
                    )
                else:
                    parts.append(
                        f"one capture was split into {crops} files — scanner "
                        "brightness/contrast and multi-pass were not applied"
                    )
            if info.get("multipass_used"):
                parts.append(
                    "multi-pass exposures were brightness-shifted, "
                    "auto-aligned and merged in software (pass files kept)"
                )
            multisample = info.get("multisample") or []
            if multisample:
                distinct = sorted(
                    {int(entry.get("pass_count") or 0) for entry in multisample}
                )
                parts.append(
                    "multi-sampled exposures: identical passes aligned "
                    "and averaged in software — the random part of the "
                    "noise falls by about the square root of "
                    + "/".join(str(count) for count in distinct)
                    + " (pass files kept)"
                )
            if depth_id != "8":
                parts.append(
                    f"output depth: {depth.DEPTH_LABELS.get(depth_id, depth_id)}; "
                    "the 8-bit captures are preserved as *_capture8.tiff"
                )
        else:
            parts.append("No exposures were scanned")
        post = info.get("post")
        if post:
            if post.get("engine"):
                parts.append(
                    f"converted with {post['engine']} into "
                    f"{post['converted_dir']}"
                )
            parts.append(
                f"archived {post['archived']} scan(s) to "
                f"{post['archive_root']}"
            )
        if stopped:
            if info.get("split"):
                parts.append(
                    "stopped before the capture started — nothing was scanned"
                )
            else:
                parts.append(
                    "stopped early — the scan in progress was allowed to finish"
                )
        if errors:
            first_nn, first_message = errors[0]
            failed = (
                f"{len(errors)} of {total} exposure(s) failed — "
                f"exposure {first_nn}: {first_message}"
            )
            parts.append(failed)
            self._banner.show(
                failed,
                SCAN_FAILED_NEXT_STEP,
                action=SESSION_ACTION,
                details="\n".join(f"exposure {nn}: {text}" for nn, text in errors),
            )
        if info.get("session_error"):
            parts.append(f"session error: {info['session_error']}")
            self._banner.show(
                f"The scan session failed: {info['session_error']}",
                SCAN_FAILED_NEXT_STEP,
                action=SESSION_ACTION,
            )

        self.set_status("; ".join(parts))
        if stopped:
            kit.show_toast(self, "Scan session stopped")
        elif outputs:
            kit.show_toast(self, f"Scan session finished — {len(outputs)} file(s)")
        else:
            kit.show_toast(self, "Scan session finished")

        # Routing: exactly one output feeds the Convert page like a
        # completed scan; several go to the Queue page — the Scan page's
        # completion callback decides (unchanged behavior).
        if self._on_scan_completed is not None and outputs:
            self._on_scan_completed(list(outputs))

    def request_stop(self):
        """Ask the running session to stop (Stop / Escape).

        Honest like the Convert page's Escape: the flag is consulted
        between exposures, so the exposure in progress finishes — all
        its passes included (issue #313).
        """
        self._stop_requested = True
        if self._session_running:
            stopping = (
                "Stopping — the scan in progress will finish, then the "
                "session ends."
            )
            self.set_status(stopping)
            kit.report_activity(
                self, SESSION_ACTION, kit.ACTIVITY_SCANNER, stopping, True
            )
            kit.show_toast(self, "Stopping after the current scan…")

    def _on_stop_clicked(self, button):
        self.request_stop()

    def _on_key_pressed(self, controller, keyval, keycode, state):
        """Escape requests a stop while a session runs; \\ flips Before/After."""
        if keyval == Gdk.KEY_Escape and self._session_running:
            self.request_stop()
            return True
        if keyval == Gdk.KEY_backslash and not (
            state & (Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.ALT_MASK)
        ):
            if isinstance(self.get_focus(), Gtk.Editable):
                return False
            mode = self._canvas.get_compare_mode()
            self._set_compare_mode("after" if mode == "before" else "before")
            return True
        return False

    def _set_session_ui(self, running):
        """Busy state: at most one scanner user at a time."""
        self._test_scan_button.set_sensitive(not running)
        self._scan_exposures_button.set_sensitive(not running)
        self._scan_archive_button.set_sensitive(not running)
        self._engine_dropdown.set_sensitive(not running)
        self._split_check.set_sensitive(not running)
        self._stop_button.set_sensitive(running)
        self._add_button.set_sensitive(not running)
        if running:
            self._start_progress()
        else:
            self._stop_progress()

    # --- status + progress ----------------------------------------------

    def set_status(self, text):
        self._status_label.set_text(text)

    def _start_progress(self):
        self._progress_bar.set_visible(True)
        self._progress_bar.pulse()
        if self._pulse_source is None:
            self._pulse_source = GLib.timeout_add(120, self._pulse_tick)

    def _stop_progress(self):
        self._progress_bar.set_visible(False)
        if self._pulse_source is not None:
            GLib.source_remove(self._pulse_source)
            self._pulse_source = None

    def _pulse_tick(self):
        if not self._progress_bar.get_visible():
            self._pulse_source = None
            return GLib.SOURCE_REMOVE
        self._progress_bar.pulse()
        return GLib.SOURCE_CONTINUE
