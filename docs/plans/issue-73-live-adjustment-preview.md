# Plan: Live adjustment preview and a reusable AdjustmentPanel (issue #73, PAR-03)

Issue: https://github.com/NRC2021/densilume/issues/73 · Tracking #70 · Milestone M0 ·
Parent plan `docs/plans/silverfast-parity.md` §3.4 · ADR-0011.

This plan is written for an **orchestration agent** that splits it into work blocks and
runs them in parallel. Each block owns a fixed set of files, lists exact steps, and ends
with verify commands that say what a pass looks like. Blocks in the same wave never touch
the same file, so their branches merge without conflicts.

Written 2026-12-01 against `origin/main` at `24d2c30`, plus PR #123 (PAR-01, still open)
for the recipe/op API. Line numbers drift once #71 and #72 land: **find code by the anchor
text quoted in each step, not by line number.**

---

## 0. Gate: do not start implementation until both of these hold

| Dependency | State on 2026-12-01 | What this plan uses from it |
|---|---|---|
| #71 PAR-01 recipe + op registry | PR #123 open | `studio/recipe.py` (`Recipe`, `exposure_to_recipe`), `studio/ops/` (`CANONICAL_ORDER`, `get(op_id).VERSION`), `adjust.clamp_levels` |
| #72 PAR-02 render engine | not started | `studio/render.py`: `render_proxy(image, recipe, max_edge=1200)` |

Project rule (CLAUDE.md): pick up an issue only once every issue in its "blocked by" list
is closed. Check with:

```bash
gh issue view 71 --repo NRC2021/densilume --json state --jq .state   # pass: CLOSED
gh issue view 72 --repo NRC2021/densilume --json state --jq .state   # pass: CLOSED
```

If #74 (PAR-04, sidecars) is in flight at the same time, it also edits
`studio/recipe.py` and `studio/ui/preview_window.py`. Whichever PR merges second rebases.
Nothing in this plan depends on #74.

## 1. Decisions taken in this plan (reviewable)

These close gaps the issue leaves open. Each is the smallest choice that meets the
acceptance criteria. Change them here, before the blocks start, not halfway through.

1. **The exposure dict stays the source of truth for scanning.** Test Scan, Scan Selected
   Exposures, split scans and Scan & Archive keep calling
   `apply_exposure_adjustments(image, exposure)` unchanged. The panel edits a `Recipe`; on
   every `changed` the window writes the panel's recipe back into the exposure's flat keys
   through a new pure inverse, `recipe.exposure_settings_from_recipe()`. This keeps the
   PAR-01 golden test and every scan test untouched. Storing the recipe itself on the
   exposure is #74's business.
2. **Only the six software adjustments move into the panel** (levels/histogram, film
   profile, sharpen, grain, Smart Heal + sensitivity, white balance). Brightness,
   contrast, multi-pass, extra-pass offset and multi-sampling are *capture* settings, not
   recipe ops. They stay in the window's existing "Exposure Settings" group, with the
   split-mode and multi-sampling greying logic unchanged.
3. **Visual row order stays as it is today** (levels card, Film profile, Sharpen, Grain
   reduction, Smart Heal, Heal sensitivity, White balance), so `docs/USER_MANUAL.md` stays
   accurate. `get_recipe()` emits ops in `ops.CANONICAL_ORDER` whatever the display order.
4. **Every existing UI string is ported verbatim.** The new strings are listed in §6.
5. **Before/after is drawn by the canvas, not rendered twice.** The canvas already draws
   the untouched preview. The live result is an *overlay* texture drawn into the selected
   exposure's box. "Before" hides the overlay, "After" draws it, "Split" draws it clipped
   to the right half of the box with a divider line. No second render is needed.
6. **Shortcut: `\` (backslash)** flips Before ↔ After (from Split it goes to Before). It is
   handled in `PreviewWindow._on_key_pressed`, beside Escape, and ignored while a text
   field has focus.
7. **Debounce and stale-drop logic lives in a small GTK-free class**,
   `studio/ui/live_preview.py:LivePreviewController`, with injectable scheduler, worker
   and main-thread hooks. That makes "exactly one debounced call" and "stale results are
   discarded" deterministic in headless tests. (This is one file beyond the issue's
   "Where" list; it keeps GLib timing out of the unit tests.)
8. **An identity recipe (no ops) or no preview image does not render**: the overlay is
   cleared at once.
9. **Smart Heal with the switch off**: the panel shows the default sensitivity (50) when
   an exposure is reselected. The exposure dict still keeps its old `heal_sensitivity`,
   because the inverse writes `heal_sensitivity` only when the op is present. This is a
   small cosmetic change from today, which showed the stored value. Flag it in the PR.

## 2. Interfaces every block codes against

These are fixed. A block that needs a change here stops and reports, rather than
improvising.

### 2.1 `studio/recipe.py` (Block A adds one function)

```python
def exposure_settings_from_recipe(recipe):
    """Inverse of exposure_to_recipe: the exposure-dict software keys a recipe sets.

    Returns a NEW dict with exactly the keys heal, wb_gains, profile, levels,
    grain and sharpen, plus heal_sensitivity only when the recipe has a
    defect_repair op. Absent ops give the "off" value: heal False,
    wb_gains None, profile None, levels (0, 1.0, 255), grain 0, sharpen 0.0.
    Raises ValueError when the exposure dict cannot express the recipe:
    a film_look whose strength is not 1.0, or an op other than the six.
    """
```

Mapping, op by op:

| Op | Exposure keys written |
|---|---|
| `defect_repair` `{sensitivity}` | `heal=True`, `heal_sensitivity=sensitivity` |
| `neutral` `{gains}` | `wb_gains=list(gains)` |
| `film_look` `{profile, strength}` | `profile=profile` (strength must be 1.0) |
| `levels` `{black, mid, white}` | `levels=(black, mid, white)` |
| `grain` `{strength}` | `grain=strength` |
| `sharpen` `{amount}` | `sharpen=amount` |

### 2.2 `studio/render.py` (from #72; read-only for this issue)

`render_proxy(image, recipe, max_edge=1200)`. The issue for #72 does not fix the return
shape. The controller accepts either a PIL image or a tuple whose first item is the image
(see `_first_image` in §2.3). Block 0 records the actual shape.

### 2.3 `studio/ui/live_preview.py` (Block B), the full module

```python
"""Debounced, generation-checked live preview renders (issue #73, PAR-03).

GTK-free so the debounce and stale-drop rules are headless-testable: the
GLib scheduler, the worker thread and the main-thread hop are injectable.
With no injection it uses GLib.timeout_add / threading / GLib.idle_add
and studio.render.render_proxy (looked up at call time, so tests can
patch it).

Issue: https://github.com/NRC2021/densilume/issues/73
"""

import threading

#: Delay after the last change before a render starts (plan §3.4).
DEBOUNCE_MS = 120


def _first_image(result):
    """render_proxy may return an image or (image, steps); take the image."""
    return result[0] if isinstance(result, tuple) else result


def _default_render(image, recipe):
    from .. import render

    return render.render_proxy(image, recipe)


class LivePreviewController:
    """Turns a burst of changes into ONE background render; drops stale results.

    ``on_result(image_or_None)`` and ``on_error(message)`` are always called
    on the main thread (through ``post_to_main``). ``image_or_None`` is None
    when there is nothing to show (no source image, or a recipe with no ops).
    """

    def __init__(self, on_result, on_error, render_fn=None, schedule=None,
                 cancel_timer=None, start_worker=None, post_to_main=None,
                 debounce_ms=DEBOUNCE_MS):
        if schedule is None or cancel_timer is None or post_to_main is None:
            import gi

            gi.require_version("GLib", "2.0")
            from gi.repository import GLib
        self._on_result = on_result
        self._on_error = on_error
        self._render = render_fn or _default_render
        self._schedule = schedule or GLib.timeout_add
        self._cancel_timer = cancel_timer or GLib.source_remove
        self._start_worker = start_worker or (
            lambda fn: threading.Thread(target=fn, daemon=True).start()
        )
        self._post = post_to_main or GLib.idle_add
        self._debounce_ms = int(debounce_ms)
        self._timer = None
        self._pending = None
        #: Bumped by every request() and cancel(); a result whose
        #: generation is not current is dropped.
        self.generation = 0
        #: How many finished renders were dropped as stale (for tests).
        self.dropped = 0

    def request(self, image, recipe):
        """Schedule a render of ``recipe`` on ``image`` after the debounce."""
        from ..recipe import Recipe

        self.generation += 1
        self._stop_timer()
        snapshot = Recipe.from_dict(recipe.to_dict())  # later edits never leak in
        self._pending = (image, snapshot)
        self._timer = self._schedule(self._debounce_ms, self._fire)

    def cancel(self):
        """Forget the pending render; any render still running is dropped."""
        self.generation += 1
        self._stop_timer()
        self._pending = None

    def _stop_timer(self):
        if self._timer is not None:
            self._cancel_timer(self._timer)
            self._timer = None

    def _fire(self):
        self._timer = None
        pending, self._pending = self._pending, None
        if pending is None:
            return False
        image, recipe = pending
        if image is None or not recipe.ops:
            self._on_result(None)
            return False
        generation = self.generation
        self._start_worker(lambda: self._work(generation, image, recipe))
        return False  # one-shot GLib timeout

    def _work(self, generation, image, recipe):
        try:
            result = _first_image(self._render(image, recipe))
        except Exception as exc:  # reported on the main thread, never raised
            self._post(self._deliver, generation, None, str(exc))
            return
        self._post(self._deliver, generation, result, None)

    def _deliver(self, generation, image, error):
        if generation != self.generation:
            self.dropped += 1
            return False
        if error is not None:
            self._on_error(error)
        else:
            self._on_result(image)
        return False
```

### 2.4 Tool contract: `studio/ui/tools/_common.py` (written in Block 0), full module

```python
"""Shared base for AdjustmentPanel tools (issue #73, PAR-03).

A tool owns the widgets for ONE recipe op. It never knows about exposures,
scanners or windows, so the same tools serve the Preview window now and
the Edit workspace later (#75).

Issue: https://github.com/NRC2021/densilume/issues/73
"""

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk  # noqa: E402

from ... import ops  # noqa: E402


def set_accessible_label(widget, label):
    """Best-effort screen-reader label for a widget (issue #8)."""
    try:
        widget.update_property([Gtk.AccessibleProperty.LABEL], [label])
    except Exception:
        pass


class Tool:
    """Base class. Subclasses set OP_ID, build ``self.rows`` in __init__,
    and implement ``set_params`` and ``_params``."""

    #: The recipe op this tool edits, e.g. "sharpen".
    OP_ID = None

    def __init__(self, on_changed):
        self._on_changed = on_changed
        self._loading = False
        #: Widgets the panel adds to its PreferencesGroup, in order.
        self.rows = []

    def set_params(self, params):
        """Show ``params`` (normalised op params without "op"/"v"), or the
        tool's off state when ``params`` is None. Never calls on_changed."""
        raise NotImplementedError

    def _params(self):
        """Current params dict, or None when the tool is off / at identity."""
        raise NotImplementedError

    def get_op(self):
        """The recipe op dict for the current widgets, or None when off."""
        params = self._params()
        if params is None:
            return None
        return {"op": self.OP_ID, "v": ops.get(self.OP_ID).VERSION, **params}

    def _emit(self):
        """Call from widget handlers; silent while set_params is loading."""
        if not self._loading:
            self._on_changed()
```

`set_accessible_label` is a copy of `_set_accessible_label` in
`studio/ui/preview_window.py` (anchor `def _set_accessible_label(widget, label):`). The
window keeps its own copy for its remaining widgets.

### 2.5 The six tools (Blocks C1, C2)

Every tool subclasses `Tool`, wraps its `set_params` body in
`self._loading = True … finally: self._loading = False`, and connects its widget signals
to handlers that call `self._emit()`.

| Module / class | `OP_ID` | Widgets (exposed attributes) | `_params()` returns | `set_params(None)` shows |
|---|---|---|---|---|
| `levels_tool.py` / `LevelsTool` | `levels` | `card` (Gtk.Box), `histogram` (HistogramWidget) | `None` if `clamp_levels(*histogram.get_levels()) == (0, 1.0, 255)`, else `{"black", "mid", "white"}` from the clamped tuple | levels `(0, 1.0, 255)` |
| `film_look_tool.py` / `FilmLookTool` | `film_look` | `row` (Adw.ActionRow), `dropdown`, `profile_ids` (`[None] + ids`) | `None` at index 0, else `{"profile": id, "strength": 1.0}` | index 0 ("None") |
| `sharpen_tool.py` / `SharpenTool` | `sharpen` | `row` (Adw.SpinRow) | `None` if value ≤ 0, else `{"amount": float(value)}` | 0 |
| `grain_tool.py` / `GrainTool` | `grain` | `row` (Adw.SpinRow) | `None` if value ≤ 0, else `{"strength": int(value)}` | 0 |
| `heal_tool.py` / `HealTool` | `defect_repair` | `switch` (Adw.SwitchRow), `sensitivity_row` (Adw.SpinRow), `note_label` (Gtk.Label) | `None` when the switch is off, else `{"sensitivity": float(value)}` | switch off, sensitivity 50 |
| `neutral_tool.py` / `NeutralTool` | `neutral` | `row` (Adw.ActionRow), `reset_button`, `on_reset` (callable or None) | `None` when no gains, else `{"gains": list(gains)}` | no gains |

Extra rules:

- **LevelsTool** also has `set_source_image(image)`, which calls
  `self.histogram.set_source(image)` and never emits. Its handler is assigned as
  `self.histogram.on_levels_changed = self._on_levels` (the HistogramWidget callback
  style, not a GObject signal). The widget fires that callback only on a marker drag,
  never from `set_levels`, so `set_params` cannot echo a change.
- **HealTool**: `sensitivity_row` and `note_label` are sensitive/visible only while the
  switch is on (update them in the switch handler *and* in `set_params`). `note_label`
  text is `HEAL_PROXY_NOTE` (§6), with the `dim-label` CSS class and wrapping on. Add it
  to `rows` as a third widget, after the sensitivity row.
- **NeutralTool** keeps `self._gains` (list or None) and `self._default_hint` (gains or
  None) and has these public methods:
  - `set_gains(gains)`: store a copy, refresh the subtitle, `_emit()`;
  - `reset()`: gains to None, refresh the subtitle, `_emit()`, then call `on_reset()` if it
    is set. The reset button's `clicked` handler calls `self.reset()`;
  - `set_default_hint(gains)`: store, refresh the subtitle, never emits.

  Subtitle rules, ported from `PreviewWindow._update_wb_row`: gains →
  `format_gains(gains)`; else a hint → `f"None — new exposures use {format_gains(hint)}"`;
  else `"None — use the Pick Color tool"`. Make `format_gains(gains)` a module-level
  function returning `f"R {r:.2f} · G {g:.2f} · B {b:.2f}"`.

Port every widget's title, subtitle, tooltip, adjustment range/step/digits and
accessible label **verbatim** from `studio/ui/preview_window.py`, between the anchors
`# Histogram + levels (markers are the levels sliders).` and
`# --- scan once, split (issue #107)`. Reference implementation of one tool, to copy the
pattern from:

```python
"""Sharpen tool: unsharp-mask amount (issue #73, PAR-03)."""

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk  # noqa: E402

from ._common import Tool, set_accessible_label  # noqa: E402


class SharpenTool(Tool):
    OP_ID = "sharpen"

    def __init__(self, on_changed):
        super().__init__(on_changed)
        self.row = Adw.SpinRow(title="Sharpen")
        self.row.set_adjustment(
            Gtk.Adjustment(
                value=0, lower=0, upper=10,
                step_increment=0.5, page_increment=2, page_size=0,
            )
        )
        self.row.set_digits(1)
        self.row.set_subtitle("Unsharp-mask amount (0 = off)")
        self.row.set_tooltip_text("Sharpening amount, 0 to 10")
        set_accessible_label(self.row, "Sharpen amount")
        self.row.connect("notify::value", lambda row, param: self._emit())
        self.rows = [self.row]

    def set_params(self, params):
        self._loading = True
        try:
            self.row.set_value(float((params or {}).get("amount", 0.0)))
        finally:
            self._loading = False

    def _params(self):
        amount = float(self.row.get_value())
        return {"amount": amount} if amount > 0 else None
```

### 2.6 `studio/ui/adjust_panel.py` (Block C3)

```python
class AdjustmentPanel(Gtk.Box):
    """Edits ONE Recipe; emits "changed" on every user edit (never on set_recipe)."""
    __gsignals__ = {"changed": (GObject.SignalFlags.RUN_FIRST, None, ())}

    tools          # dict op_id -> Tool, in display order (tools.TOOL_CLASSES)
    def set_recipe(self, recipe)          # Recipe; tools whose op is absent get set_params(None)
    def get_recipe(self)                  # NEW Recipe: ops in ops.CANONICAL_ORDER;
                                          # source/output carried over from the last set_recipe
    def set_source_image(self, image)     # -> tools["levels"].set_source_image(image)
    def set_description(self, text)       # the group's description
    def set_editable(self, editable)      # group.set_sensitive(editable)
```

- Layout: a vertical `Gtk.Box` holding one `Adw.PreferencesGroup(title=PANEL_TITLE)`.
  Every row of every tool is added to that group in `TOOL_CLASSES` order.
- `set_recipe` raises `ValueError` if the recipe has an op with no tool. It sets every
  tool (absent ops → `set_params(None)`) and then emits nothing.
- `studio/ui/tools/__init__.py` (written by C3) exports
  `TOOL_CLASSES = (LevelsTool, FilmLookTool, SharpenTool, GrainTool, HealTool, NeutralTool)`.

### 2.7 `studio/ui/preview_canvas.py` additions (Block D)

```python
COMPARE_MODES = ("after", "before", "split")

def pil_to_texture(image):          # -> Gdk.MemoryTexture (R8G8B8), no temp file
def compare_layout(px_box, zoom, pan, mode):
    """Widget-space placement of the live overlay. Pure; ValueError on an unknown mode.
    "before" -> None. "after" -> {"image": r, "clip": r, "divider": None} where r is the
    box as (x, y, w, h). "split" -> {"image": r, "clip": right half of r,
    "divider": x of the box's vertical centre}."""

class PreviewCanvas:
    def set_overlay(self, texture, px_box)   # texture None clears; queue_draw()
    def clear_overlay(self)
    def get_overlay(self)                    # None or (texture, px_box tuple of 4 floats)
    def set_compare_mode(self, mode)         # ValueError if not in COMPARE_MODES; queue_draw()
    def get_compare_mode(self)               # default "after"
```

## 3. Work blocks and waves

| Wave | Block | Owns (only these files) | Needs | Suited to |
|---|---|---|---|---|
| 0 | **G0** gate + skeleton | `studio/ui/tools/__init__.py` (placeholder), `studio/ui/tools/_common.py` | #71, #72 closed | local orchestrator |
| 1 | **A** recipe inverse | `studio/recipe.py`, `tests/test_recipe.py` | G0 | local orchestrator |
| 1 | **B** live controller | `studio/ui/live_preview.py`, `tests/test_live_preview.py` | G0 | local orchestrator |
| 1 | **C1** simple tools | `studio/ui/tools/{levels,film_look,sharpen,grain}_tool.py` | G0 | local orchestrator |
| 1 | **C2** stateful tools | `studio/ui/tools/{heal,neutral}_tool.py` | G0 | local orchestrator |
| 1 | **D** canvas overlay | `studio/ui/preview_canvas.py`, `tests/test_preview_canvas.py` | G0 | local orchestrator |
| 1 | **F** docs | `docs/USER_MANUAL.md`, `CHANGELOG.md`, `TASK_BOARD.md` | G0 | local orchestrator |
| 2 | **C3** panel | `studio/ui/adjust_panel.py`, `studio/ui/tools/__init__.py`, `tests/test_adjust_panel.py` | C1, C2 | local orchestrator |
| 3 | **E** window integration | `studio/ui/preview_window.py`, `tests/test_preview_window.py` | A, B, C3, D | **frontier agent** (see below) |
| 4 | **V** verify + PR | none (fixes go back to the owning block) | all | either |

**Which agent should take which block.** A, B, D, F, C1 and C2 are fully specified above
and suit the local 7–9B orchestrator tier. **E should go to a frontier agent (Claude)**:
it removes about 230 lines from a 2,762-line window, rewires threading and GLib
callbacks, and retargets about 15 existing GUI tests whose intent must be kept. That is
the kind of judgement work a small model compounds mistakes on. If no frontier agent is
available, run E as one block on its own and review its diff by hand.

**Where tests can run.** GTK tests need Linux with a display (`xvfb-run`). The Windows
worktree runs only the pure tests (A, B, D's `compare_layout`), and only with Pillow
installed. Every block that touches GTK (C1, C2, C3, D, E) is verified on the Linux
project host or by CI.

**Branches.** Feature branch `feat/issue-73-live-adjustment-preview` from `origin/main`
after the gate. Each block works on `feat/issue-73-<block>` (for example
`feat/issue-73-b-live-controller`) cut from the feature branch, then merges back in wave
order. File ownership is disjoint, so these merges cannot conflict.
Commit messages: `feat: <what> (issue #73)` or `test: …`/`docs: …`.

---

## 4. Block steps

Conventions for every block:

- Run from the repo root with system `python3` (it has PIL + PyGObject).
- New test files open with a docstring naming issue #73 and the command to run them, as
  `tests/test_layouts.py` does.
- After each block: `ruff check --select E9,F401,F821,F823 studio/ tests/` must print
  `All checks passed!` (CI's rule set). Where ruff is missing, check by eye for unused
  imports.

### Block G0: gate and skeleton

1. Run the two `gh issue view` commands in §0. **Pass:** both print `CLOSED`. Otherwise
   stop and report "blocked".
2. `git fetch origin && git switch -c feat/issue-73-live-adjustment-preview origin/main`.
   **Pass:** `git status` is clean, on the new branch.
3. Record the render_proxy contract:
   `python3 -c "import inspect, studio.render as r; print(inspect.signature(r.render_proxy)); print(r.render_proxy.__doc__)"`.
   **Pass:** the signature starts `(image, recipe`. Write the return shape (image, or
   `(image, steps)`) into the PR description draft. If the first two parameters are
   different, stop and report: §2.3's `_default_render` needs adjusting.
4. Baseline: `xvfb-run -a python3 -m unittest discover -s tests 2>&1 | tail -3`.
   **Pass:** `OK` (skips allowed). Save the test count for comparison in V.
5. Create `studio/ui/tools/_common.py` with the exact content of §2.4. Create
   `studio/ui/tools/__init__.py` with only the docstring
   `"""AdjustmentPanel tools, one module per recipe op (issue #73, PAR-03)."""`.
   **Pass:** `python3 -c "import studio.ui.tools._common as c; print(c.Tool.OP_ID)"`
   prints `None`.
6. Commit `feat: AdjustmentPanel tool base class (issue #73)` and push the branch.

### Block A: `exposure_settings_from_recipe`

1. In `studio/recipe.py`, directly after `def exposure_to_recipe`, add the function from
   §2.1. Implementation: start from the off values; loop over `recipe.ops`; for each op
   write the keys in the §2.1 table; raise `ValueError(f"film_look strength {s} cannot be
   stored on an exposure (only 1.0)")` for strength ≠ 1.0, and
   `ValueError(f"op {op_id!r} cannot be stored on an exposure")` for any other op. Return
   a NEW dict and never mutate `recipe`.
2. In `tests/test_recipe.py`, add a class `ExposureSettingsFromRecipeTests` with:
   - `test_round_trip_over_the_exposure_matrix`: for each exposure in a matrix (all off;
     each of the six on alone; all six on; levels `(10, 2.0, 200)`; heal at 0 and 100;
     sharpen 0.5 and 10; grain 1 and 7; two different profile ids from
     `filmprofiles.PROFILES`), assert
     `exposure_to_recipe({**e, **exposure_settings_from_recipe(exposure_to_recipe(e))}).to_dict() == exposure_to_recipe(e).to_dict()`.
   - `test_absent_ops_give_off_values` (an empty `Recipe()` gives exactly the six off
     values and no `heal_sensitivity` key).
   - `test_heal_sensitivity_only_with_defect_repair`.
   - `test_film_look_strength_other_than_one_raises` (`Recipe(ops=[{"op": "film_look",
     "v": 1, "profile": <id>, "strength": 0.5}])` → `ValueError`).
   - `test_recipe_is_not_mutated` (compare `to_dict()` before and after).
3. **Verify:** `python3 -m unittest tests.test_recipe -v 2>&1 | tail -3` → `OK`.

### Block B: `LivePreviewController`

1. Create `studio/ui/live_preview.py` with the exact content of §2.3.
2. Create `tests/test_live_preview.py` (no GTK; must run under the filmscan venv too).
   Fakes: `schedule(ms, fn)` appends `(ms, fn)` to a list and returns its index + 1;
   `cancel_timer(id)` records the id; `start_worker(fn)` appends `fn` to a list (does not
   run it); `post_to_main(fn, *args)` calls `fn(*args)` at once; `render_fn` records
   `(image, recipe)` and returns a marker. Use a 4×4 PIL image and `recipe.Recipe(ops=[{"op":
   "sharpen", "v": 1, "amount": a}])`. Tests:
   - `test_debounce_is_120_ms` (`DEBOUNCE_MS == 120` and the scheduled `ms` is 120).
   - `test_burst_gives_one_render_with_the_last_recipe`: three `request`s → two timer
     cancels, then fire the last scheduled fn, run the worker → exactly one render call
     whose recipe ops equal the third request's.
   - `test_stale_result_is_dropped`: request 1, fire, keep worker 1; request 2, fire, keep
     worker 2; run worker 1 → `on_result` not called and `dropped == 1`; run worker 2 →
     `on_result` called once with worker 2's marker.
   - `test_cancel_drops_in_flight_result`.
   - `test_empty_recipe_or_no_image_clears_without_render` (`on_result(None)`, zero render
     calls).
   - `test_render_error_goes_to_on_error` (render raises `ValueError("bad")` → `on_error`
     receives `"bad"`; `on_result` not called).
   - `test_recipe_snapshot_ignores_later_edits` (mutate `recipe.ops[0]["amount"]` after
     `request`; the render sees the old value).
   - `test_tuple_result_is_unwrapped` (render returns `(marker, ["sharpen"])` →
     `on_result(marker)`).
3. **Verify:** `python3 -m unittest tests.test_live_preview -v 2>&1 | tail -3` → `OK`, and
   `~/.venvs/filmscan/bin/python -m pytest tests/test_live_preview.py -q` → all pass (no
   skips: the module is GTK-free).

### Block C1: levels, film look, sharpen and grain tools

1. Create `studio/ui/tools/sharpen_tool.py` exactly as in §2.5.
2. Create `grain_tool.py` (`GrainTool`) on the same pattern. Port the `_grain_row`
   construction from `preview_window.py` (anchor `self._grain_row = Adw.SpinRow(title="Grain reduction")`).
   Params `{"strength": int(value)}`.
3. Create `film_look_tool.py` (`FilmLookTool`). Port the `_profile_row` and
   `_profile_dropdown` construction (anchor `self._profile_row = Adw.ActionRow(`),
   including the `profile_ids` list. `set_params` selects
   `profile_ids.index(params["profile"])` and falls back to 0 for an unknown id.
4. Create `levels_tool.py` (`LevelsTool`). Port the `levels_box` card (anchor
   `# Histogram + levels`). The card is `self.card`, the widget `self.histogram`. Import
   `HistogramWidget` from `..histogram_widget` and `clamp_levels` from `...adjust`.
5. **Verify (Linux):** `xvfb-run -a python3 -c "import gi; gi.require_version('Gtk','4.0'); from gi.repository import Gtk; Gtk.init(); from studio.ui.tools import sharpen_tool, grain_tool, film_look_tool, levels_tool as m; print('ok')"`
   prints `ok`. The behaviour tests come in C3.

### Block C2: heal and neutral tools

1. Create `studio/ui/tools/heal_tool.py` (`HealTool`). Port `_heal_switch` and
   `_heal_sensitivity_row` (anchor `self._heal_switch = Adw.SwitchRow(title="Smart Heal")`),
   keeping the `&amp;` in the subtitle (it is markup). Add `note_label` with
   `HEAL_PROXY_NOTE` from §6 as a module constant. Follow the HealTool rules in §2.5.
2. Create `studio/ui/tools/neutral_tool.py` (`NeutralTool`, `format_gains`). Port
   `_wb_row` and `_wb_reset_button` (anchor `self._wb_row = Adw.ActionRow(title="White balance")`)
   and the subtitle rules of `_update_wb_row`. Follow the NeutralTool rules in §2.5.
3. **Verify (Linux):** the same import check as C1 for `heal_tool, neutral_tool` prints `ok`.

### Block C3: AdjustmentPanel

1. Write `studio/ui/tools/__init__.py`: keep the docstring, import the six classes, and
   define `TOOL_CLASSES` (§2.6).
2. Create `studio/ui/adjust_panel.py` with `AdjustmentPanel` per §2.6 and the
   `PANEL_TITLE` constant from §6.
   `get_recipe()`: `ops_list = [op for op_id in ops.CANONICAL_ORDER if op_id in self.tools for op in [self.tools[op_id].get_op()] if op is not None]`,
   then `Recipe(ops=ops_list, source=self._source, output=self._output)`.
3. Create `tests/test_adjust_panel.py` (`@unittest.skipUnless(GTK_AVAILABLE, …)` plus the
   display canary pattern of `_DisplayTestCase` in `tests/test_preview_window.py`). Count
   `changed` with `panel.connect("changed", lambda p: counter.append(1))`. Tests:
   - `test_set_recipe_round_trips_every_op`: use the full exposure from Block A's matrix,
     `set_recipe(exposure_to_recipe(e))`, then `get_recipe().to_dict()["ops"]` equals the
     input's ops.
   - `test_set_recipe_emits_nothing`.
   - `test_each_control_emits_exactly_one_change`: sharpen row `set_value(2.5)`, grain
     `set_value(3)`, profile dropdown `set_selected(1)`, heal switch `set_active(True)`,
     heal sensitivity `set_value(70)`, histogram `on_levels_changed(10, 2.0, 200)`,
     neutral `set_gains([1.1, 1.0, 0.9])`: each adds exactly 1 to the counter, and
     `get_recipe()` reflects it.
   - `test_identity_controls_leave_no_ops` (all at off → `get_recipe().ops == []`).
   - `test_ops_come_out_in_canonical_order` (op ids in the recipe follow
     `ops.CANONICAL_ORDER`).
   - `test_heal_note_shows_only_when_heal_is_on` (`note_label.get_visible()`, text equals
     `HEAL_PROXY_NOTE`).
   - `test_neutral_reset_clears_and_calls_on_reset`.
   - `test_set_source_image_does_not_emit`.
   - `test_no_trademarks_or_hardware_claims`: read the source of `adjust_panel.py` and every
     file in `studio/ui/tools/`; assert none contains `NegaFix`, `SRDx`, `iSRD`, `GANE`,
     `AACO` or `Digital ICE`, and none matches the regex `\bAI\b`. (Leave out a bare
     "infrared": the Smart Heal subtitle correctly says there is NO infrared channel.)
4. **Verify (Linux):** `xvfb-run -a python3 -m unittest tests.test_adjust_panel -v 2>&1 | tail -3`
   → `OK`, with 0 skipped under xvfb.

### Block D: canvas overlay and compare modes

1. In `studio/ui/preview_canvas.py`:
   - add `GLib` to the `from gi.repository import …` line;
   - add `COMPARE_MODES`, `pil_to_texture` and `compare_layout` (§2.7) as module-level
     code beside `preview_to_widget`. `pil_to_texture`: convert to `"RGB"` when needed,
     then `Gdk.MemoryTexture.new(w, h, Gdk.MemoryFormat.R8G8B8, GLib.Bytes.new(rgb.tobytes()), w * 3)`;
   - in `PreviewCanvas.__init__`, beside `self._texture = None`, add
     `self._overlay = None`, `self._overlay_box = None` and `self._compare_mode = "after"`;
   - add the five methods of §2.7. In `set_preview`, call `self.clear_overlay()` (a new
     preview makes the old overlay meaningless);
   - in `do_snapshot`, directly after the `snapshot.append_texture(self._texture, rect)`
     block, draw the overlay when `self._overlay is not None`. Get the layout from
     `compare_layout(self._overlay_box, zoom, pan, self._compare_mode)`; if it is not None,
     `push_clip(Graphene.Rect().init(*layout["clip"]))`,
     `append_texture(self._overlay, Graphene.Rect().init(*layout["image"]))`, `pop()`. For
     a divider, `append_color(Gdk.RGBA(*SELECTED_BORDER), Graphene.Rect().init(divider - 1, y, 2, h))`
     using the image rect's `y` and `h`;
   - in the selected-box branch, skip the `SELECTED_FILL` `append_color` while
     `self._overlay is not None` (the blue tint would falsify the colours being judged).
     Keep the border and handles.
2. In `tests/test_preview_canvas.py`, add:
   - a pure (no-display) class `CompareLayoutTests`: "before" → None; "after" → clip ==
     image == the box in widget space (use `zoom=2.0, pan=(10, 20)` and check against
     `preview_to_widget`); "split" → clip is the right half and the divider is the centre
     x; an unknown mode → `ValueError`;
   - a GTK class `OverlayTests`: default mode "after"; `set_compare_mode("bogus")` raises;
     `set_overlay(tex, box)` then `get_overlay()` returns `(tex, box)`; `clear_overlay()` →
     None; `set_preview(...)` clears the overlay; `pil_to_texture(Image.new("RGB", (7, 5)))`
     has `get_width() == 7` and `get_height() == 5`; an `"L"` image converts without error.
3. **Verify:** `python3 -m unittest tests.test_preview_canvas -v 2>&1 | tail -3` → `OK`
   (under `xvfb-run -a` on Linux).

### Block F: documentation (runs in wave 1; the strings are fixed in §6)

1. `docs/USER_MANUAL.md`, section `### The preview window (`Preview`)`:
   - describe the split into **Exposure Settings** (capture: brightness, contrast,
     multi-pass, multi-sampling) and **Adjustments** (levels, film profile, sharpen,
     grain, Smart Heal, white balance);
   - say that adjustments now show live inside the selected exposure's box, about a tenth
     of a second after you stop moving a control, with no scan; that the scan still writes
     the adjusted result to a NEW `_adjusted` file; and that originals are never modified;
   - document the `View:` buttons `After` / `Before` / `Split` and the `\` key;
   - quote `HEAL_PROXY_NOTE` verbatim and explain it (the preview is a downscaled crop, so
     the defects found can differ slightly from the full-resolution scan);
   - quote the `Live preview failed: …` status.
2. `CHANGELOG.md` → `## [Unreleased]`: under `### Added`, "Live adjustment preview in the
   Preview window (GitHub #73, PAR-03)…"; under `### Changed`, "The preview window's
   adjustment rows moved into a reusable Adjustments panel…". Follow the bold-lead style
   of the existing entries.
3. `TASK_BOARD.md`: add or update the PAR-03 / #73 row (In review → Done after merge),
   following the PAR-01 row that PR #123 added.
4. **Verify:** `grep -c "Approximate preview; the final render runs at full resolution." docs/USER_MANUAL.md` ≥ 1;
   `grep -n "#73" CHANGELOG.md TASK_BOARD.md` shows both files.

### Block E: preview window integration (frontier agent)

All edits are in `studio/ui/preview_window.py` unless noted. Keep the anchors' comments
style (`# --- … ---`).

1. **Imports.** Add `from .adjust_panel import AdjustmentPanel`,
   `from .live_preview import LivePreviewController`, and `pil_to_texture` to the existing
   `from .preview_canvas import …`. Add the §6 constants for the window
   (`LIVE_PREVIEW_DESCRIPTION`, `VIEW_*`, `LIVE_PREVIEW_FAILED`).
2. **Sidebar.** In `_build_sidebar`, delete everything from
   `# Histogram + levels (markers are the levels sliders).` up to (not including)
   `# --- scan once, split (issue #107)`. In its place:
   ```python
   # --- adjustments: a reusable recipe panel (issue #73) -----------
   self._adjust_panel = AdjustmentPanel()
   self._adjust_panel.connect("changed", self._on_adjustments_changed)
   self._adjust_panel.tools["neutral"].on_reset = lambda: self.set_status(
       "White balance removed from the selected exposure."
   )
   sidebar.append(self._adjust_panel)
   ```
   `self._settings_group` keeps the capture rows and its existing description texts.
3. **Live controller.** In `__init__`, before `self._build_ui()`:
   `self._live_box = None` and
   `self._live = LivePreviewController(self._on_live_result, self._on_live_error)`.
4. **Delete** the methods `_on_levels_changed`, `_on_profile_changed`,
   `_on_sharpen_changed`, `_on_grain_changed`, `_on_heal_toggled`,
   `_on_heal_sensitivity_changed`, `_format_gains`, `_update_wb_row` and `_on_wb_reset`.
   Replace `_refresh_histogram(exposure)` with `_selected_crop(exposure)`, which returns
   the crop (same body, `return crop` instead of `set_source`).
5. **`_update_exposure_settings`.** Remove the lines that set the moved widgets (levels,
   profile, sharpen, grain, heal, sensitivity), the `_heal_sensitivity_row.set_sensitive`
   line, `_refresh_histogram` and `_update_wb_row`. Then:
   - no selection: `self._adjust_panel.set_recipe(recipe.Recipe())`,
     `set_source_image(None)`, `set_editable(False)`,
     `set_description("Select an exposure (or add one) to adjust its settings.")`,
     `self.tools["neutral"].set_default_hint(self._default_wb_gains)` (the same on both
     paths), then `self._live.cancel()` and `self._canvas.clear_overlay()`;
   - with a selection: inside a `try`,
     `self._adjust_panel.set_recipe(recipe.exposure_to_recipe(exposure))`; on
     `ValueError as exc`, `set_status(f"These adjustment settings are invalid: {exc}")` and
     `set_recipe(recipe.Recipe())`. Then `set_source_image(self._selected_crop(exposure))`,
     `set_editable(True)`, `set_description(LIVE_PREVIEW_DESCRIPTION)` and
     `self._request_live_preview()`.
6. **New methods** (put them under `# --- live preview (issue #73) ---`, after the
   per-exposure settings section):
   ```python
   def _on_adjustments_changed(self, panel):
       exposure = self._selected_exposure()
       if exposure is None:
           return
       exposure.update(recipe.exposure_settings_from_recipe(panel.get_recipe()))
       self._request_live_preview()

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
       self._live.request(self._selected_crop(exposure), self._adjust_panel.get_recipe())

   def _on_live_result(self, image):
       if image is None or self._live_box is None:
           self._canvas.clear_overlay()
       else:
           self._canvas.set_overlay(pil_to_texture(image), self._live_box)

   def _on_live_error(self, message):
       self._canvas.clear_overlay()
       self.set_status(LIVE_PREVIEW_FAILED.format(message=message))
   ```
7. **White balance from the pick tool** (`_on_use_wb`): with a selection, replace
   `exposure["wb_gains"] = gains` with `self._adjust_panel.tools["neutral"].set_gains(gains)`.
   That emits `changed`, which writes the gains to the exposure and renders. Without a
   selection, keep the default-gains lines and add
   `self._adjust_panel.tools["neutral"].set_default_hint(gains)`. Remove the
   `self._update_wb_row(exposure)` call. The status texts stay unchanged.
8. **New preview** (`show_preview`): directly before `self._run_detection()`, add
   `self._live.cancel()` (the canvas clears its own overlay in `set_preview`).
9. **Compare buttons.** In `_build_toolbar`, after `toolbar.append(self._zoom_100_button)`,
   add a separator, a `Gtk.Label(label=VIEW_LABEL)` with `dim-label`, and a `Gtk.Box` with
   the `linked` CSS class holding three `Gtk.ToggleButton`s (`After`, `Before`, `Split`).
   Group them with `set_group(first)`, give each a tooltip and accessible label from §6,
   and store them in `self._compare_buttons = {"after": …, "before": …, "split": …}`. Each
   `toggled` handler calls `self._canvas.set_compare_mode(mode)` only when
   `button.get_active()`. Set "after" active last.
   Add `def _set_compare_mode(self, mode): self._compare_buttons[mode].set_active(True)`.
10. **Shortcut.** In `_on_key_pressed`, before `return False`:
    ```python
    if keyval == Gdk.KEY_backslash and not (
        state & (Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.ALT_MASK)
    ):
        if isinstance(self.get_focus(), Gtk.Editable):
            return False
        mode = self._canvas.get_compare_mode()
        self._set_compare_mode("after" if mode == "before" else "before")
        return True
    ```
11. **Clean up imports.** Run ruff. `filmprofiles`, `HistogramWidget`, `clamp_levels` and
    `NO_LEVELS` may now be unused in this file. Remove only the ones ruff reports
    (F401), and check `NO_LEVELS` with `grep -n NO_LEVELS studio/ui/preview_window.py`
    before deleting it (tests import some module names).
12. **Retarget the existing tests** in `tests/test_preview_window.py`. Keep each test's
    intent and assertions; change only how it reaches the widget:

    | Old reference | New reference |
    |---|---|
    | `window._profile_dropdown` | `window._adjust_panel.tools["film_look"].dropdown` |
    | `window._sharpen_row` | `window._adjust_panel.tools["sharpen"].row` |
    | `window._grain_row` | `window._adjust_panel.tools["grain"].row` |
    | `window._heal_switch` | `window._adjust_panel.tools["defect_repair"].switch` |
    | `window._heal_sensitivity_row` | `window._adjust_panel.tools["defect_repair"].sensitivity_row` |
    | `window._histogram` | `window._adjust_panel.tools["levels"].histogram` |
    | `window._wb_row` | `window._adjust_panel.tools["neutral"].row` |
    | `window._on_wb_reset(None)` | `window._adjust_panel.tools["neutral"].reset_button.emit("clicked")` |

    Find every use with
    `grep -nE '_(profile_dropdown|sharpen_row|grain_row|heal_switch|heal_sensitivity_row|histogram|wb_row|on_wb_reset)\b' tests/*.py`.
    **Pass:** after the edit, the same grep finds only the `_adjust_panel.tools[...]`
    forms. Check the `_settings_group` tests by reading them: the group still exists and
    still goes insensitive without a selection. Add one assertion there that
    `window._adjust_panel` is insensitive too. **Do not change any test in
    `TestScanTests`, `ScanSessionTests`, `MultiSampleSessionTests`, `SplitScanSessionTests`,
    `BatchSessionTests` or `ScanAndArchiveTests`.** Those must pass unmodified; that is
    acceptance criterion 3.
13. **New test class** `LivePreviewTests(_DisplayTestCase)` in
    `tests/test_preview_window.py`. In `setUp`: call `stub_scanner_probes(self)`, build a
    strip with `build_strip(scratch / "preview.tiff")`, and run `window.show_preview(...)`
    with the dict shape the existing `PreviewWindowTests` use. Patch
    `studio.render.render_proxy` with a recording fake that returns
    `Image.new("RGB", image.size, colour)`, a different colour per call. Patch
    `preview_window_module.pil_to_texture` with `lambda im: ("tex", im.getpixel((0, 0)))`
    so the overlay can be identified. Tests:
    - `test_panel_change_gives_one_debounced_render_with_the_current_recipe`: select
      exposure 0; set sharpen 1.0, 2.0, 3.0 without pumping;
      `wait_until(lambda: calls)`; then pump 300 ms more. Assert `len(calls) == 1` and the
      recipe's ops are `[{"op": "sharpen", "v": 1, "amount": 3.0}]` (acceptance 1).
    - `test_stale_result_is_discarded`: the first fake call blocks on a `threading.Event`.
      Change sharpen, wait until call 1 starts, change it again, release the event, wait
      until call 2's overlay appears. Assert the overlay is call 2's colour and
      `window._live.dropped == 1` (acceptance 1).
    - `test_before_after_toggles_the_displayed_image`: after a result,
      `canvas.get_compare_mode() == "after"` and `get_overlay()` is not None; call
      `window._on_key_pressed(None, Gdk.KEY_backslash, 0, Gdk.ModifierType(0))` → "before";
      again → "after"; activate the Split button → "split". Check with `compare_layout`
      that "before" draws nothing (acceptance 2).
    - `test_identity_recipe_clears_the_overlay_without_rendering`.
    - `test_panel_values_reach_the_scan_path`: set sharpen 2.5 in the panel, then
      `adjustment_steps(window._canvas.exposures[0]) == ["sharpen"]`.
    - `test_pick_white_balance_updates_panel_and_exposure`.
    - `test_live_preview_never_modifies_the_preview_tiff`: `sha256` of the preview TIFF
      before and after a render is equal (standing requirement).
    - `test_render_error_is_reported_honestly`: the fake raises `ValueError("boom")` →
      the status contains `Live preview failed: boom` and there is no overlay.
14. **Verify (Linux):**
    `xvfb-run -a python3 -m unittest tests.test_preview_window -v 2>&1 | tail -3` → `OK`.
    Then `grep -nE 'Adw.SpinRow\(title="Sharpen"|HistogramWidget\(\)|title="Smart Heal"' studio/ui/preview_window.py`
    → no output (acceptance 4: the sidebar code has moved out).

### Block V: verification and PR

1. `ruff check --select E9,F401,F821,F823 studio/ tests/` → `All checks passed!`
2. `xvfb-run -a env GTK_A11Y=none python3 -m unittest discover -s tests -v 2>&1 | tail -3`
   → `OK`. The test count is G0's baseline plus the new tests, and no previously passing
   test is skipped or deleted.
3. `~/.venvs/filmscan/bin/python -m pytest tests/ -q` → passes; GTK tests skip;
   `test_live_preview.py` and Block A's tests run.
4. Smoke (Linux host): `timeout 5 python3 -m studio; echo $?` → `124` and no
   `GLib-GIO-CRITICAL` in the output. Then
   `timeout 8 ~/.local/bin/densilume ~/Downloads/Test.tiff` → same (after `./install.sh`).
5. Manual check on the host, no scanner needed: open Preview with a cached preview
   (`~/.cache/densilume/preview.tiff`), select a box, drag Sharpen and switch a film
   profile. The box updates within about a quarter second, `\` flips Before/After, and
   Split shows a divider. Turn Smart Heal on and check that the note appears. Record
   pass/fail in the PR.
6. Push `feat/issue-73-live-adjustment-preview`. Open the PR titled
   `feat: live adjustment preview and reusable AdjustmentPanel (issue #73)`, with
   `Closes #73` in the body, G0's render_proxy note, decision 9 flagged, and the
   acceptance checklist ticked with the test names that prove each item. Wait for CI to go
   green.

## 5. Acceptance criteria → proof

| Criterion (issue #73) | Proved by |
|---|---|
| One debounced `render_proxy` call with the current recipe | B `test_burst_gives_one_render_with_the_last_recipe`; E `test_panel_change_gives_one_debounced_render_with_the_current_recipe` |
| Stale results are discarded | B `test_stale_result_is_dropped`; E `test_stale_result_is_discarded` |
| Before/after toggles the displayed image | D `CompareLayoutTests`; E `test_before_after_toggles_the_displayed_image` |
| Test Scan and Scan Selected Exposures behave as before | the scan test classes listed in E step 12 pass **unmodified** |
| Sidebar code has moved out of `preview_window.py` | E step 14 grep; the rows now live in `studio/ui/tools/` |
| Originals never modified | E `test_live_preview_never_modifies_the_preview_tiff`; the PAR-01 golden test still passes |
| Honest labels, no trademarks | C3 `test_no_trademarks_or_hardware_claims`; `HEAL_PROXY_NOTE` |
| App process stays stdlib + PIL + PyGObject | no new imports beyond these (ruff + review) |
| Docs updated | Block F verify |

## 6. New UI strings (the single source for code and the manual)

| Constant (module) | Text |
|---|---|
| `PANEL_TITLE` (`adjust_panel.py`) | `Adjustments` |
| `LIVE_PREVIEW_DESCRIPTION` (`preview_window.py`) | `Changes show live in the selected exposure's box; the scan writes them to a NEW file. Originals are never modified.` |
| `HEAL_PROXY_NOTE` (`tools/heal_tool.py`) | `Approximate preview; the final render runs at full resolution.` |
| `VIEW_LABEL` | `View:` |
| `VIEW_AFTER` / tooltip / accessible label | `After` / `Show the selected exposure with its adjustments (\ switches Before and After)` / `Show adjusted preview` |
| `VIEW_BEFORE` / tooltip / accessible label | `Before` / `Show the selected exposure without adjustments (\ switches Before and After)` / `Show original preview` |
| `VIEW_SPLIT` / tooltip / accessible label | `Split` / `Left half without adjustments, right half with them` / `Show before and after side by side` |
| `LIVE_PREVIEW_FAILED` | `Live preview failed: {message}` |

Every other string is ported unchanged. Remember the Python escape for the backslash in
the tooltips (`"\\ switches"`).

## 7. Risks and what to do about them

- **Smart Heal on a proxy can be slow.** `adjust.smart_heal` may call the venv inpainter
  for large masks, which takes seconds. It runs on the worker thread and stale results
  are dropped, so the UI never blocks. The note sets expectations. Don't add a heal-off
  shortcut for previews; that would make the preview lie.
- **GLib timing in GUI tests.** E's tests use the real 120 ms timer through `wait_until`.
  Keep timeouts generous (10 s) and never `time.sleep` on the main thread.
- **Tests that read `exposure["heal_sensitivity"]` after turning heal off** may notice
  decision 9. If one does, keep the test's intent and record the behaviour change in the
  PR, rather than adding window-specific state to the panel.
- **CI's libadwaita is older than the host's** (ubuntu-latest). Use only `Gtk.ToggleButton`
  grouping, `Adw.PreferencesGroup`, `Adw.SpinRow`, `Adw.SwitchRow` and `Adw.ActionRow`,
  which are already used in this file. Do not use `Adw.ToggleGroup`.
- **#74 edits the same window.** Coordinate as §0 says. The panel's
  `get_recipe`/`set_recipe` is exactly the seam #74 and #75 need.
