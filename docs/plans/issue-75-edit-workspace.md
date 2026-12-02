# Plan: PAR-05 Edit workspace (issue #75), split into parallel work blocks

**Date:** 2026-12-01
**Issue:** [#75](https://github.com/NRC2021/densilume/issues/75), part of #70, milestone M0
**Governing docs:** `docs/plans/silverfast-parity.md` §3.4, `ADR-0011`
**Blocked by:** #73 (AdjustmentPanel) and #74 (sidecars). Those depend on #71 and #72.
**Audience:** an orchestration agent that hands blocks to worker agents,
some of them small local models (7–9B). Every step names the file, the
function and the command, and every step has a verify line.

---

## 0. Read this first

### 0.1 When this plan may start

On 2026-12-01, #71, #72, #73 and #74 were all **open**. #71 had a branch
(`origin/feat/issue-71-recipe-op-registry`); the others had none. Do not
start Wave 1 until block **B0** (below) passes. B0 checks that all four
are merged and records their real function names.

### 0.2 Where commands run

Every `python3` command in this plan runs on the **Linux project host**,
from the repo root, with the system `python3`, which has PIL and
PyGObject. The Windows worktree this plan was written in has neither PIL
nor `gi`, so no test can run there. If a worker has no Linux host, push
the branch and let CI run the tests (`.github/workflows/ci.yml`).

- Full suite, headless as CI runs it: `xvfb-run -a python3 -m unittest discover -s tests -v`
- One module: `python3 -m unittest tests.test_recipe_edit -v`
- Lint, as CI runs it: `ruff check --select E9,F401,F821,F823 studio/ tests/`
- On the project host, git is `~/.local/bin/git` and commits are made as
  `Dmax <dmax@localhost>`.

### 0.3 Rules every block follows

These come from the issue's standing requirements and `CLAUDE.md`. A
block that breaks one is not done.

1. **Originals are never modified.** Each block that reads an image has a
   test that compares the source file's bytes before and after.
2. **App-process code is stdlib + PIL + PyGObject only.** No numpy, no
   cv2, no pip installs.
3. **Pure modules** (`studio/recipe_edit.py`, `studio/presets.py`,
   `studio/edit_io.py`) import no GTK and no `studio.ui`. They raise
   `ValueError` on bad parameters. The exception is `edit_io.save_edit`
   and `edit_io.apply_preset_to_files`, which never raise and return
   result dicts instead, like `render_file`.
4. **GUI tests** skip without a display. Copy the `setUpClass` from
   `tests/test_shortcuts.py` class `ShortcutGuiWiringTests` (lines ~95–115).
5. **Tests never touch the scanner or the installed converters.** Stub
   `get_all_adapters` as `tests/test_shortcuts.py` `setUp` does.
6. **Test files open with a docstring** that names issue #75 and gives the
   command to run them (copy the docstring layout of `tests/test_layouts.py`).
   Scratch space is `/tmp/opencode` when that folder exists (copy
   `make_scratch_dir` from `tests/test_shortcuts.py`).
7. **Honest labels.** No "AI", "ICE" or "infrared" in any string. No
   LaserSoft names (NegaFix, SRDx, GANE, AACO, …). The UI strings are
   fixed in §3; use them exactly.
8. **One owner per shared file.** Only the block named in §2.3 may edit
   that file. This rule is what makes the parallel waves safe.
9. **Commit messages:** `type: description (issue #75)`, where type is
   `feat`, `fix`, `docs`, `refactor`, `test` or `chore`.

### 0.4 Decisions this plan takes (the owner can overrule them)

| # | Question | Decision in this plan | Why |
|---|---|---|---|
| E1 | Pane or window? | **An 8th pane, "Edit"** (Ctrl+8) | The issue names `studio/ui/edit_page.py` and Ctrl+8. A pane gets Ctrl+8 from the existing `win.page-N` loop for free. |
| E2 | Where does the saved sidecar go? | **Beside the source**, `<source>.densilume.json` (the #74 name), overwritten on each save | The sidecar is the source's recipe. Overwriting a sidecar is allowed; overwriting an image is not. |
| E3 | `<stem>_edited.tiff` already exists | Use the first free name: `<stem>_edited-2.tiff`, `-3`, … | "Never overwrites" holds, and a second save still works. |
| E4 | Partial paste and presets | **Merge**: each incoming op replaces the op with the same id, or is added. Ops the target has and the paste doesn't are kept. Whole-recipe paste replaces the whole ops list. | Presets are "named partial recipes". A merge can't remove an op; whole paste can. |
| E5 | Copy and paste shortcuts | **None.** Toolbar buttons only. | Ctrl+C and Ctrl+V belong to text fields. The issue asks only for Ctrl+Z and Ctrl+Shift+Z. |
| E6 | Undo scope | **Edit pane only**, one history per open file, at most 100 states | The issue puts undo under the Edit workspace. The Preview window gets copy/paste and presets, not undo. |
| E7 | "Open With" into Edit | **Keep "Open With" routing as it is.** Add an **"Open in Edit"** button to the Convert pane's input row. A file opened with "Open With" reaches Edit in one more click. | `tests/test_open_with.py` pins today's routing and its "no toast" rule (`test_single_tiff_routes_exactly_as_before`). A `--edit` desktop action would change `studio/main.py` command-line handling, which is where the #11 "Open With" crash happened. **This narrows the issue's wording. Ask the owner before merging.** Alternative: a `[Desktop Action edit]` in `install.sh` plus `--edit` handling in `main.py`, as a follow-up issue. |
| E8 | Output depth | Use `recipe.output["depth"]`. Offer no depth control in this issue. | 16/48-bit output is #76 (PAR-06). |

### 0.5 Which agent should take each block

| Block | Difficulty | Suggested agent |
|---|---|---|
| B0 gate, B1, B2, B6, B8 | Mechanical, fully specified | Local orchestrator tier (`qwen3.5:9b`) |
| B3 | Pure, but it touches the #72/#74 APIs | Local `qwen3.5:9b`; check its diff closely |
| B4, B5, B7 | GTK4 widgets, threading, signal guards | A frontier model (Claude), or a human. A 7–9B model is likely to get the threading and the `changed`-signal guard wrong. |
| B9 | Acceptance run and the PR | Orchestrator; the owner signs off on E7 |

---

## 1. Interfaces this plan assumes from #71–#74

The #71 names are real (read from `origin/feat/issue-71-recipe-op-registry`
on 2026-12-01). The #72–#74 names come from those issues' scope text and
**must be checked in B0**.

| From | Name | Assumed shape |
|---|---|---|
| #71 (real) | `studio.recipe.Recipe` | dataclass with `ops`, `source`, `output`, `app`; the constructor validates and raises `ValueError`; `to_dict()`, `Recipe.from_dict(d)` |
| #71 (real) | `studio.recipe.load(path)`, `save(recipe, path)` | `save` is atomic and requires a `.json` suffix |
| #71 (real) | `studio.recipe.source_from_file(path, kind="unknown")` | source block with sha256 and size; read-only |
| #71 (real) | `studio.ops.CANONICAL_ORDER`, `REGISTRY`, `validate_ops(ops)`, `step_labels(ops)` | `validate_ops` returns the normalised list; each op module has `LABEL` |
| #72 | `studio.render.render_file(src, recipe, out, depth="8") -> dict` | never raises; refuses to overwrite `src`; the result dict has a success flag and a message |
| #72 | `studio.render.render_proxy(image, recipe, max_edge=1200) -> PIL.Image` | in-process |
| #73 | `studio.ui.adjust_panel.AdjustmentPanel(Gtk.Box)` | edits a `Recipe`, emits `changed`; has a way to set and get the recipe |
| #73 | the before/after toggle and its shortcut | its key must not collide with Ctrl+Z or Ctrl+Shift+Z |
| #73 | the debounce + worker + generation-counter code in the Preview window | reuse it if it is a separate helper; copy the pattern if not |
| #74 | sidecar helpers, assumed to be `studio.recipe.sidecar_path(capture)`, `load_sidecar(capture)`, `save_sidecar(recipe, capture)` | sidecar file `<capture>.densilume.json` |

---

## 1a. Resolved names (B0, 2026-12-02)

Verified on `feat/issue-75-edit-workspace` at `origin/main` `54995b4`.
Workers use this table over §1 where the two differ.

| §1 assumed | Real name / shape | Where |
|---|---|---|
| `render_file` result "success flag and a message" | flag key is **`success`** (bool), message key is **`error`** (str or None). Full keys: `success, error, depth, backend, bits_per_sample, output_path, input_unchanged, steps, recipe_hash`. `edit_io.save_edit`'s own result dict keeps `ok`/`message` per §4.3 (it wraps this one). | `studio/render.py:172` |
| `recipe.sidecar_path(capture)` | `sidecar_path(capture_path)`; raises ValueError on empty path or a `.densilume.json` path | `studio/recipe.py:345` |
| `save_sidecar(recipe, capture)` | `save_sidecar(recipe, capture_path) -> Path` | `studio/recipe.py:383` |
| `load_sidecar(capture)` returns a recipe | `load_sidecar(image_path) -> dict` with `status` (`"loaded"` / `"missing"` / `"corrupt"`), `recipe`, `path`, `hash`, `message`; **never raises**. `open_for_edit` maps `status` to the §3 note. Also `find_sidecar(image_path) -> Path|None` (wider candidate search). | `studio/recipe.py:375,391` |
| AdjustmentPanel emits `changed` | `changed` fires **only** from user edits (`_on_tool_changed`), never from `set_recipe` (docstring pins it). Keep the §4.5 `_applying` guard anyway. | `studio/ui/adjust_panel.py:31` |
| `Recipe`, `to_dict()`, `Recipe.from_dict(d)` | real; ops are dicts `{"op": id, "v": version, **params}`; constructor validates via `ops.validate_ops` and raises ValueError; `to_dict()` includes `"schema"` | `studio/recipe.py:147` |
| `source_from_file(path, kind="unknown")` | real, as assumed | `studio/recipe.py:224` |
| `render_proxy(image, recipe, max_edge=1200)` | real, as assumed. `render(image, recipe, upto=None) -> (image, steps)` | `studio/render.py:40,91` |
| #73 before/after toggle key | the `\` key (no conflict with Ctrl+Z / Ctrl+Shift+Z) | `studio/ui/preview_window.py:1029` |
| `export.sanitize_batch_name(name)` | returns `""` for unusable / non-str input (B2 turns `""` into ValueError) | `studio/export.py:191` |
| (new, found in B3) `recipe.output["depth"]` and `render_file(depth=...)` speak **different vocabularies** | `output.depth` is validated against `depth.OUTPUT_DEPTHS = ("8", "16-gray", "48-rgb", "64-rgba")` while `render_file` accepts `"8"`, `"16"`, `"48"`. §4.3 step 3 is implemented literally (`depth=saved.output["depth"]`): every recipe this issue creates has depth `"8"` (E8 offers no depth control), so it renders; a hand-written deeper sidecar fails honestly in `render_file`'s own words. Flagged for the owner / PAR-06. | `studio/depth.py:57`, `studio/render.py:207` |

B0 baseline (untouched branch): **693 tests OK**
(`python3 -m unittest discover -s tests`). No key in §4.6 was taken
(`grep -rn "<primary>z\|<primary><shift>z\|<primary>8" studio/` — empty).

---

## 2. Work blocks and waves

### 2.1 Dependency graph

```
B0 gate
 ├─ Wave 1 (parallel): B1 recipe_edit · B2 presets · B3 edit_io
 ├─ Wave 2 (parallel): B4 RecipeToolbar · B5 EditPage      (B5 merges after B4)
 ├─ Wave 3 (parallel): B6 window + routing · B7 Preview window toolbar
 └─ Wave 4 (serial):   B8 docs · B9 acceptance + PR
```

B5 imports `RecipeToolbar` from B4. Both can be written at the same time
from the contract in §4.4, but B5's GUI tests can only run once B4 is
merged into the feature branch. Merge B4 first, then rebase B5 on it.

### 2.2 Branches

1. The feature branch is `feat/issue-75-edit-workspace`, made from
   `origin/main` **after** B0 passes. The single PR for #75 comes from it.
2. Each block works on its own branch `feat/issue-75-b<N>-<slug>` from the
   feature branch, in its own worktree, and merges back into the feature
   branch in wave order: B1, B2, B3, then B4, B5, then B6, B7, then B8.
3. Before merging a block back, rebase it on the feature branch and run
   the full suite (§0.2).

### 2.3 Who owns which file

| File | Owner block | Everyone else |
|---|---|---|
| `studio/recipe_edit.py`, `tests/test_recipe_edit.py` | B1 | read only |
| `studio/presets.py`, `tests/test_presets.py` | B2 | read only |
| `studio/edit_io.py`, `tests/test_edit_io.py` | B3 | read only |
| `studio/ui/recipe_toolbar.py`, `tests/test_recipe_toolbar.py` | B4 | read only |
| `studio/ui/edit_page.py`, `tests/test_edit_page.py` | B5 | read only |
| `studio/ui/window.py`, `tests/test_shortcuts.py`, `studio/ui/library_page.py`, `studio/ui/compare_page.py`, `studio/ui/convert_page.py`, `tests/test_edit_routing.py` | B6 | do not touch |
| `studio/ui/preview_window.py`, `tests/test_preview_window.py` | B7 | do not touch |
| `docs/USER_MANUAL.md`, `README.md`, `CHANGELOG.md`, `TASK_BOARD.md`, `AGENTS.md`, `CLAUDE.md` | B8 | do not touch |

---

## 3. Fixed UI strings

Use these strings exactly. B8 copies them into `docs/USER_MANUAL.md`
verbatim. `{name}`, `{file}` and the like are filled in at run time.

| Where | String |
|---|---|
| Sidebar row and page title | `Edit` |
| Edit pane, empty state | `Open a TIFF to edit it. The original file is never changed.` |
| Edit pane, open button | `Open Files…` |
| Edit pane, save button | `Save Edited Copy` |
| Edit pane, batch button | `Apply Preset to All Files…` |
| Edit pane, batch stop button | `Stop` |
| Edit pane, undo / redo buttons (tooltips) | `Undo (Ctrl+Z)` / `Redo (Ctrl+Shift+Z)` |
| Toast after save | `Saved {render_name} and its settings` |
| Toast when save fails | `Could not save: {message}` |
| Toast when the sidecar is unreadable | `Saved settings for {file} could not be read — starting from defaults` |
| Status after a batch | `Preset "{name}": {ok} of {total} files saved` |
| Status after a stopped batch | `Stopped — {ok} of {total} files saved; the file already running finished` |
| Toolbar | `Copy Settings`, `Copy Selected Settings…`, `Paste Settings`, `Presets` |
| Toolbar popover button | `Copy` |
| Presets menu | `Save as Preset…`, `Delete Preset…` |
| Save-preset dialog | title `Save as Preset`, entry placeholder `Preset name`, buttons `Cancel` / `Save` |
| Delete-preset dialog | heading `Delete preset "{name}"?`, buttons `Cancel` / `Delete` |
| Toast, empty paste | `Nothing to paste — copy settings first` |
| Toast, paste done | `Pasted {n} setting(s)` |
| Toast, preset applied | `Applied preset "{name}"` |
| Library pane button | `Open in Edit` |
| Compare pane button | `Edit Selected Output` |
| Convert pane, input row button | `Open in Edit` |
| Convert pane, result row button | `Edit` |
| F1 help lines | `Ctrl+8 — Switch to the Edit pane`, `Ctrl+Z — Undo the last settings change in the Edit pane`, `Ctrl+Shift+Z — Redo the settings change you undid in the Edit pane` |

---

## 4. Contracts (the code every block writes or calls)

### 4.1 `studio/recipe_edit.py` (B1): pure, stdlib + `studio.recipe` + `studio.ops`

```python
HISTORY_LIMIT = 100

def pick_ops(recipe, op_ids=None) -> list:
    """Deep copies of the recipe's ops, in canonical order.
    op_ids None -> every op. Otherwise an iterable of str, each in
    ops.CANONICAL_ORDER (ValueError if not). Ids the recipe lacks are skipped."""

def merge_ops(recipe, ops, replace_all=False) -> Recipe:
    """A NEW Recipe with recipe.source/output/app and merged ops.
    replace_all=True -> the ops list is exactly `ops`.
    Otherwise each incoming op replaces the target op with the same "op"
    id, or is added; the result is sorted by CANONICAL_ORDER index.
    The input recipe and ops are never mutated. Bad ops -> ValueError
    (raised by the Recipe constructor)."""

class RecipeHistory:
    def __init__(self, initial, limit=HISTORY_LIMIT): ...
        # ValueError if initial is not a Recipe or limit is not an int >= 1
    @property
    def current(self) -> Recipe: ...      # a fresh Recipe built from the stored dict
    @property
    def can_undo(self) -> bool: ...
    @property
    def can_redo(self) -> bool: ...
    def push(self, recipe) -> bool: ...
        # False and no change if recipe.to_dict() == current's dict.
        # Otherwise store recipe.to_dict() (deep copy), clear redo, and drop
        # the oldest undo state beyond `limit`. ValueError if not a Recipe.
    def undo(self) -> "Recipe | None": ...  # None when nothing to undo
    def redo(self) -> "Recipe | None": ...
    def reset(self, recipe) -> None: ...    # new current; both stacks emptied

class RecipeClipboard:
    def copy(self, recipe, op_ids=None) -> int: ...
        # stores pick_ops(recipe, op_ids); whole = (op_ids is None); returns op count
    @property
    def has_content(self) -> bool: ...      # True after any copy, even of 0 ops when whole
    def op_ids(self) -> list: ...           # ids held, in order
    def paste_onto(self, recipe) -> Recipe: ...
        # ValueError("nothing to paste") when empty;
        # whole -> merge_ops(recipe, held, replace_all=True); partial -> merge_ops(recipe, held)
    def clear(self) -> None: ...

CLIPBOARD = RecipeClipboard()   # the one app-wide clipboard: the Edit pane and Preview window share it
```

Store snapshots as `to_dict()` dicts, never as live `Recipe` objects. That
is what makes "undo restores states exactly" true.

### 4.2 `studio/presets.py` (B2): pure, stdlib + `studio.ops` + `studio.export`

Copy the structure of `studio/layouts.py` (issue #102): one JSON file per
preset, atomic write, `directory` passed first so tests use a temp dir.

```python
SCHEMA = "densilume.preset/1"
NAME_MAX = 64

def default_presets_dir() -> Path:      # Path.home() / ".config" / "densilume" / "presets"
def preset_filename(name) -> str:       # export.sanitize_batch_name(name) + ".json";
                                        # ValueError if that returns "" or name is not a str
def save_preset(directory, name, ops) -> Path:
    # name: stripped, 1..NAME_MAX chars, else ValueError
    # ops: ops.validate_ops(ops), at least 1 op, else ValueError
    # payload {"schema": SCHEMA, "name": <display name>, "ops": <validated ops>}
    # mkdir(parents=True, exist_ok=True); atomic write (tmp + os.replace,
    # as layouts._write_payload); saving the same name again replaces it
def load_preset(directory, name) -> dict:   # {"name", "ops"}; ValueError if missing, bad JSON, wrong schema or bad ops
def list_presets(directory) -> list:        # display names sorted case-insensitively;
                                            # a corrupt file is skipped, never raised; a missing dir -> []
def delete_preset(directory, name) -> bool: # True if a file was removed
```

### 4.3 `studio/edit_io.py` (B3): pure, file I/O only, no GTK

```python
EDITED_SUFFIX = "_edited"

def edited_output_path(src) -> Path:
    # <dir>/<stem>_edited.tiff; if it exists, <stem>_edited-2.tiff, -3, ...
    # Never returns an existing path and never returns src.
    # ValueError if src is not a .tif/.tiff path.

def open_for_edit(src) -> tuple:            # (Recipe, note_or_None)
    # sidecar valid   -> (its recipe, None)
    # sidecar missing -> (Recipe(ops=[], source=recipe.source_from_file(src)), None)
    # sidecar corrupt -> (that default recipe,
    #     "Saved settings for {file} could not be read — starting from defaults")
    # {file} is Path(src).name. Never modifies src or the sidecar.

def save_edit(src, recipe, render_file=None) -> dict:
    # Never raises. render_file defaults to studio.render.render_file (import it
    # inside the function, so tests can pass a stub).
    # 1. saved = Recipe(ops=recipe.ops, source=source_from_file(src),
    #                    output=recipe.output, app=recipe.app)   # fresh source block
    # 2. out = edited_output_path(src)
    # 3. result = render_file(src, saved, out, depth=saved.output["depth"])
    # 4. only if the render succeeded: save the sidecar (the #74 helper)
    # returns {"ok": bool, "render": str|None, "sidecar": str|None, "message": str}
    # ValueError/OSError anywhere -> {"ok": False, ..., "message": str(exc)}

def apply_preset_to_files(paths, ops, render_file=None, stop_check=None, progress=None) -> list:
    # For each path in order: if stop_check and stop_check(): stop (honest stop:
    # checked BETWEEN files only). recipe, _ = open_for_edit(path);
    # merged = merge_ops(recipe, ops); r = save_edit(path, merged, render_file);
    # r["path"] = str(path); append r; if progress: progress(index, total, r).
    # Never raises; a failure on one file does not stop the others.
```

### 4.4 `studio/ui/recipe_toolbar.py` (B4): GTK widget

```python
class RecipeToolbar(Gtk.Box):
    def __init__(self, get_recipe, set_recipe, notify=None,
                 clipboard=None, presets_dir=None): ...
        # get_recipe() -> Recipe ; set_recipe(Recipe) -> None
        # notify(str) shows a toast or status line; default no-op
        # clipboard defaults to recipe_edit.CLIPBOARD;
        # presets_dir defaults to presets.default_presets_dir()
    # Methods the buttons call and the tests call directly:
    def copy_all(self) -> int: ...
    def copy_selected(self, op_ids) -> int: ...
    def paste(self) -> bool: ...                 # False + "Nothing to paste…" toast when empty
    def apply_preset(self, name) -> bool: ...    # load_preset + merge_ops + set_recipe; toast
    def save_preset(self, name, op_ids=None) -> "Path | None": ...
    def delete_preset(self, name) -> bool: ...
    def refresh_presets(self) -> list: ...       # rebuilds the Presets menu; returns names
```

Widgets: a horizontal box with the buttons in §3. "Copy Selected
Settings…" opens a `Gtk.Popover` with one `Gtk.CheckButton` per op in
`get_recipe().ops`, labelled with the op module's `LABEL`, plus a `Copy`
button. "Presets" is a `Gtk.MenuButton` whose popover lists one button per
preset (click = apply), then `Save as Preset…` and `Delete Preset…`.
Use `Adw.AlertDialog` for the two dialogs. Every `ValueError` from B1/B2
becomes a `notify(str(exc))`; the toolbar never raises into GTK.

### 4.5 `studio/ui/edit_page.py` (B5): GTK page

```python
class EditPage(Gtk.Box):
    def __init__(self, settings=None, **kwargs): ...
    def open_files(self, paths) -> int: ...     # TIFFs only; adds to the file list,
                                                # selects the first new one; returns count added
    def get_current_path(self) -> "str | None": ...
    def get_current_recipe(self) -> "Recipe | None": ...
    def undo(self) -> bool: ...                 # False when nothing to undo or no file
    def redo(self) -> bool: ...
    def save_current(self) -> dict: ...         # runs edit_io.save_edit on a worker thread;
                                                # returns the result dict when called from tests
                                                # with run_sync=True (see below)
```

Give `save_current` and the batch method a `run_sync=False` keyword. With
`run_sync=True` they run inline and return the result, so tests need no
main loop. The buttons call them with the default.

Layout, left to right:
1. **File list:** a `Gtk.ListBox` of open files, with `Open Files…` above it
   (`Gtk.FileDialog.open_multiple`, TIFF filter).
2. **Canvas:** reuse `studio.ui.preview_canvas.PreviewCanvas`. Call
   `set_tool("pan")`, never add exposures, and show the proxy with
   `set_preview(texture, px_size, dpi)`, where `dpi = image.info.get("dpi", (300, 300))[0]`.
   Build the texture the way `studio/ui/preview_window.py` line ~1033 does
   (`Gdk.Texture.new_for_pixbuf`). Add zoom buttons that call `zoom_fit`,
   `zoom_100`, `zoom_in` and `zoom_out`. Add the #73 before/after toggle.
3. **Right column:** `RecipeToolbar` on top, then `AdjustmentPanel`, then
   `Save Edited Copy` and `Apply Preset to All Files…` at the bottom, with a
   status label and `Undo`/`Redo` icon buttons
   (`edit-undo-symbolic`, `edit-redo-symbolic`).

State per open file: `self._docs[path] = {"recipe": Recipe, "history": RecipeHistory, "base": PIL.Image or None}`.
Switching files keeps each file's unsaved recipe for the session.

Live preview: copy the #73 pattern. On the panel's `changed`, debounce
about 120 ms with `GLib.timeout_add`. When it fires, (a) `history.push(recipe)`,
which coalesces a slider drag into one undo step, and (b) run
`render_proxy(base, recipe)` in a `threading.Thread(daemon=True)`. Bump a
generation counter on each request and drop any result whose generation
is stale. Every UI update goes through `GLib.idle_add`.

**The signal guard (the likeliest bug):** `undo`, `redo`, file switching
and paste all call the panel's set-recipe method, and the panel may emit
`changed` in response. Set `self._applying = True` around those calls, and
have the `changed` handler skip `history.push` while it is set (it still
re-renders). Without the guard, an undo pushes a new state and clears redo.

Batch: `Apply Preset to All Files…` asks for a preset (an `Adw.AlertDialog`
with a dropdown of `presets.list_presets(...)`), then runs
`edit_io.apply_preset_to_files` over every open file on a worker thread,
with `stop_check` wired to the `Stop` button. Show the status strings
from §3.

### 4.6 Window wiring (B6)

- `PAGES` gets an 8th entry: `("edit", "Edit", "document-edit-symbolic")`.
  That alone adds `win.page-8` and Ctrl+8 through the existing loops.
- `_build_page`: `elif page_id == "edit": page = EditPage(settings=settings)`.
- `SHORTCUT_ACCELS` gains `"win.undo": ["<primary>z"]` and
  `"win.redo": ["<primary><shift>z"]`.
- `_install_shortcut_actions` gains `("undo", self._on_action_undo)` and
  `("redo", self._on_action_redo)`. Each handler calls the Edit page's
  `undo()`/`redo()` **only when** `self._stack.get_visible_child_name() == "edit"`;
  otherwise it does nothing.
- `SHORTCUT_HELP_TEXT` gains the three lines from §3: Ctrl+8 after the
  Ctrl+7 line, and Ctrl+Z and Ctrl+Shift+Z after that.
- New public method:

```python
def open_in_edit(self, paths) -> int:
    """Send TIFFs to the Edit pane and show it. Non-TIFFs are skipped with the
    same toasts handle_opened_files uses. Returns the number routed."""
```

- `library_page.py`: an `Open in Edit` button beside the refresh button,
  sensitive only while a file is selected (`self._flow_box` is
  `SelectionMode.SINGLE`). It calls `root.open_in_edit([path])`, using the
  same root lookup as `_on_file_activated` (line ~261). Double-click still
  goes to Convert.
- `compare_page.py`: an `Edit Selected Output` button, sensitive only when
  `get_selected_output()` is not `None`. It calls `root.open_in_edit([path])`.
- `convert_page.py`: (a) an `Open in Edit` suffix button on the input row,
  sensitive when an input path is set; (b) in `_add_result_row` (line ~753),
  for `status == "pass"` rows with TIFF outputs, an `Edit` suffix button that
  calls `root.open_in_edit(outputs)`.
- Do **not** change `handle_opened_files` (decision E7).

### 4.7 Preview window (B7)

Above the #73 `AdjustmentPanel` in `studio/ui/preview_window.py`, add a
`RecipeToolbar`. Its `get_recipe` returns the panel's current recipe for
the selected exposure. Its `set_recipe` hands the recipe to the panel
through the same path the panel's own edits take, so the exposure, the
live preview and (after #74) the sidecar all update. With no exposure
selected, the toolbar is insensitive. No undo here (decision E6).

---

## 5. The blocks, step by step

Each step ends in a **Verify** line. Do not start the next step until it
passes.

### B0: Gate (orchestrator, before anything else)

1. `gh issue view 71 --json state -q .state` and the same for 72, 73, 74.
   **Verify:** all four print `CLOSED`. If not, stop; this plan waits.
2. `git fetch origin && git log --oneline -1 origin/main`.
   **Verify:** the merge commits for #71–#74 appear in
   `git log --oneline origin/main | head -40`.
3. Check every assumed name in §1:
   ```bash
   grep -n "^def render_file\|^def render_proxy\|^def render" studio/render.py
   grep -n "def .*sidecar" studio/recipe.py
   grep -n "class AdjustmentPanel\|def set_recipe\|def get_recipe\|\"changed\"" studio/ui/adjust_panel.py
   grep -n "before\|after" studio/ui/window.py studio/ui/preview_window.py | grep -i "accel\|<primary>\|shortcut"
   grep -n "\"ok\"\|'ok'\|return {" studio/render.py | head -20
   ```
   **Verify:** each grep finds the name. Write the real names into a new
   §1a "Resolved names" table in this file, one row for each assumed name
   that differs (for example, the result-dict success key of `render_file`).
   Workers use §1a over §1.
4. Confirm that no key in §4.6 is taken: `grep -rn "<primary>z\|<primary><shift>z\|<primary>8" studio/`.
   **Verify:** no output.
5. Create the feature branch: `git switch -c feat/issue-75-edit-workspace origin/main && git push -u origin feat/issue-75-edit-workspace`.
   **Verify:** `git status` says the branch tracks `origin/feat/issue-75-edit-workspace`.
6. Run the full suite once on the untouched branch.
   **Verify:** it passes. Write the test count down; later blocks only add tests.

### B1: `studio/recipe_edit.py` (Wave 1)

1. Write `studio/recipe_edit.py` to the §4.1 contract, with a module
   docstring that names issue #75 and gives the test command.
   **Verify:** `python3 -c "import studio.recipe_edit as m; print(m.HISTORY_LIMIT, m.CLIPBOARD)"` prints `100 <studio.recipe_edit.RecipeClipboard ...>`.
2. Write `tests/test_recipe_edit.py` with at least these tests:
   - `pick_ops`: all ops by default; a subset; canonical order kept; an
     unknown id raises `ValueError`; the result is a deep copy (mutating it
     leaves the recipe unchanged).
   - `merge_ops`: replaces a same-id op; adds a new op in canonical order;
     keeps target-only ops; `replace_all=True` gives exactly the incoming
     ops; source and output come from the target; the input is not mutated.
   - `RecipeHistory`: push A, B, C, then undo, undo, redo returns states
     whose `to_dict()` equal B, then C, exactly; pushing an equal recipe
     returns `False`; a push after an undo clears redo; `limit=3` keeps only
     the newest 3 undo states; `reset` empties both stacks; `limit=0` and a
     non-Recipe `initial` raise `ValueError`.
   - `RecipeClipboard`: an empty `paste_onto` raises `ValueError`; a whole
     copy then paste replaces the ops; a partial copy then paste merges.

   Build recipes with real #71 ops, for example
   `Recipe(ops=[{"op": "levels", "v": 1, "black": 10, "mid": 1.0, "white": 240}])`.
   **Verify:** `python3 -m unittest tests.test_recipe_edit -v` passes.
3. **Verify:** the ruff command in §0.2 prints nothing.
4. Commit `feat: recipe history, clipboard and op merge for the Edit pane (issue #75)`
   and `test: recipe history, clipboard and merge (issue #75)`.

### B2: `studio/presets.py` (Wave 1)

1. Write `studio/presets.py` to the §4.2 contract. Model it on
   `studio/layouts.py` lines 194–290 (`_write_payload`, `save_layout`,
   `load_layout`, `list_layouts`, `delete_layout`).
   **Verify:** `python3 -c "import studio.presets as p; print(p.default_presets_dir())"` prints a path ending in `.config/densilume/presets`.
2. Write `tests/test_presets.py`. Pass a temp directory to every call;
   never touch the real `~/.config`. Cover: save then load round-trips
   name and ops; save the same name twice gives one file with the new ops;
   `list_presets` is sorted and skips a corrupt file you write by hand;
   a missing directory gives `[]`; delete returns `True`, then `False`;
   an empty name, a name longer than 64, `"../x"` (it must sanitise to a
   plain file name inside the directory), empty ops, an unknown op and
   out-of-order ops each raise `ValueError`.
   **Verify:** `python3 -m unittest tests.test_presets -v` passes.
3. **Verify:** ruff prints nothing.
4. Commit `feat: named setting presets under ~/.config/densilume/presets (issue #75)`.

### B3: `studio/edit_io.py` (Wave 1)

1. Write `studio/edit_io.py` to the §4.3 contract, using the §1a names from B0.
   **Verify:** `python3 -c "import studio.edit_io"` prints nothing and exits 0.
2. Write `tests/test_edit_io.py`. Make the source TIFF in the test with
   `Image.new("RGB", (64, 48), (120, 90, 60)).save(path)`. Record
   `path.read_bytes()` before every test and assert it is unchanged after.
   Cover:
   - `edited_output_path`: `a.tiff` gives `a_edited.tiff`; with that file
     present it gives `a_edited-2.tiff`; a `.png` raises `ValueError`.
   - `open_for_edit`: no sidecar gives empty ops and the right sha256; a
     valid sidecar gives its recipe; a sidecar of `"{not json"` gives the
     default recipe plus the note string from §3.
   - **Acceptance 1:** `save_edit` with the real `render_file`, then
     `open_for_edit` on the same source, gives a recipe whose `ops` and
     `output` equal what was saved; the render file exists and is new;
     the source bytes are unchanged.
   - `save_edit` with a stub `render_file` that returns a failure gives
     `ok=False` and writes **no** sidecar.
   - `save_edit` never raises: a stub `render_file` that raises `OSError`
     gives `ok=False`.
   - **Acceptance 2:** save a preset with `presets.save_preset` in a temp
     directory, load it, and run `apply_preset_to_files` on 3 fresh TIFFs:
     3 results with `ok=True`, 3 `*_edited.tiff` files, 3 sidecars, all 3
     sources byte-identical.
   - `stop_check` that returns `True` after the first file: 1 result, 1 render.
   **Verify:** `python3 -m unittest tests.test_edit_io -v` passes.
3. **Verify:** ruff prints nothing.
4. Commit `feat: open, save and batch-apply for the Edit pane, never overwriting (issue #75)`.

### B4: `studio/ui/recipe_toolbar.py` (Wave 2)

1. Write the widget to §4.4, with the exact strings from §3.
   **Verify:** `python3 -c "import studio.ui.recipe_toolbar"` exits 0.
2. Write `tests/test_recipe_toolbar.py` (GUI skip pattern, §0.3 rule 4).
   Build the toolbar with a fresh `RecipeClipboard()`, a temp `presets_dir`,
   and a list as `notify`. Hold the recipe in a variable that `set_recipe`
   assigns. Cover: `copy_all` then `paste` onto a different recipe; an
   empty `paste` returns `False` and notifies `Nothing to paste — copy settings first`;
   `copy_selected(["levels"])` then `paste` merges only levels;
   `save_preset` then `refresh_presets` lists it; `apply_preset` merges it;
   `delete_preset` removes it.
   **Verify:** `xvfb-run -a python3 -m unittest tests.test_recipe_toolbar -v` passes.
3. Commit `feat: copy, paste and presets toolbar for recipes (issue #75)`.

### B5: `studio/ui/edit_page.py` (Wave 2, merge after B4)

1. Write `EditPage` to §4.5. Keep it under about 600 lines. If it grows
   past that, move the live-preview helper into its own small module
   instead of growing the page.
   **Verify:** `python3 -c "import studio.ui.edit_page"` exits 0.
2. Write `tests/test_edit_page.py` (GUI skip pattern). Stub `render_proxy`
   with `mock.patch` so no test waits on rendering, and call the save and
   batch methods with `run_sync=True`. Cover:
   - `open_files([tiff, "x.png"])` returns 1, and `get_current_path()` is the TIFF.
   - Set a recipe through the panel, fire the debounce callback directly,
     then `undo()` gives the previous recipe exactly (`to_dict()` equal),
     and `redo()` brings it back. **Undo must not clear redo** (the §4.5 guard).
   - `save_current(run_sync=True)` writes `<stem>_edited.tiff` and a
     sidecar; the source bytes are unchanged.
   - Two open files keep separate recipes and histories.
   **Verify:** `xvfb-run -a python3 -m unittest tests.test_edit_page -v` passes.
3. Commit `feat: Edit pane for existing files with live preview and undo/redo (issue #75)`.

### B6: Window wiring and routing (Wave 3)

1. Change `studio/ui/window.py` as §4.6 says.
   **Verify:** `python3 -c "from studio.ui.window import PAGES, SHORTCUT_ACCELS as A; print(len(PAGES), A['win.undo'], A['win.redo'], A['win.page-8'])"`
   prints `8 ['<primary>z'] ['<primary><shift>z'] ['<primary>8']`.
2. Update `tests/test_shortcuts.py`:
   - in `test_help_text_mentions_every_shortcut`, add `"Ctrl+8"`, `"Ctrl+Z"`
     and `"Ctrl+Shift+Z"` to the fragment tuple;
   - in `test_accelerators_do_not_conflict`, change the count line to
     `self.assertEqual(len(tokens), 4 + 8 + 2 + 2)` and its comment to
     `# Ctrl+O/S/E/P + eight panes + Escape + F1 + undo/redo` (16 keys);
   - in the GUI class, add a test: with the Edit pane visible, activating
     `win.undo` calls the page's `undo` (patch it with `mock.patch.object`);
     with another pane visible it is not called.
   **Verify:** `xvfb-run -a python3 -m unittest tests.test_shortcuts -v` passes,
   including `test_accelerators_do_not_conflict` (acceptance 4).
3. Add the Library, Compare and Convert buttons from §4.6.
4. Write `tests/test_edit_routing.py` (GUI skip pattern, adapters stubbed
   as in `tests/test_shortcuts.py`). Cover: `open_in_edit([tiff])` returns 1
   and selects the `edit` nav row; a non-TIFF is skipped with a toast; each
   new button calls `open_in_edit` with the right path (patch
   `StudioWindow.open_in_edit`).
   **Verify:** `xvfb-run -a python3 -m unittest tests.test_edit_routing tests.test_open_with -v`
   passes. `test_open_with` must pass **unchanged** (decision E7).
5. Commit `feat: Edit pane in the sidebar, Ctrl+8, undo/redo shortcuts and Open in Edit routes (issue #75)`.

### B7: Preview window toolbar (Wave 3)

1. Add the `RecipeToolbar` to `studio/ui/preview_window.py` as §4.7 says.
2. Add tests to `tests/test_preview_window.py`: copy the settings of
   exposure 1, select exposure 2, paste, and exposure 2's recipe now has
   exposure 1's ops; a preset applied in the Preview window changes the
   selected exposure only.
   **Verify:** `xvfb-run -a python3 -m unittest tests.test_preview_window -v`
   passes, including every test that existed before (Test Scan and Scan
   Selected Exposures unchanged).
3. Commit `feat: copy, paste and presets between exposures in the Preview window (issue #75)`.

### B8: Docs (Wave 4)

1. `docs/USER_MANUAL.md`:
   - change "seven panes" to "eight panes" at lines ~47 and ~121, and add
     **Edit** to the pane list there;
   - add a section `## Editing existing files (the Edit pane)` after the
     Compare section. Cover: opening files (the `Open Files…` button and
     the four `Open in Edit`/`Edit`/`Edit Selected Output` routes), live
     preview, `Save Edited Copy` (writes `<name>_edited.tiff` and
     `<name>.tiff.densilume.json`, never changes the original; the `-2`
     rule), undo and redo, and `Apply Preset to All Files…` with the honest
     Stop wording from §3;
   - add a subsection on copy, paste and presets, saying where presets are
     stored (`~/.config/densilume/presets/`), that a partial paste or preset
     only adds or replaces settings, and that it is shared with the Preview
     window;
   - add Ctrl+8, Ctrl+Z and Ctrl+Shift+Z wherever the manual lists shortcuts
     (`grep -n "Ctrl+7" docs/USER_MANUAL.md README.md`);
   - say plainly that "Open With" still opens one file in Convert and that
     `Open in Edit` there moves it to Edit (decision E7).
   Every UI string must match §3 character for character.
2. `README.md`: `### The 7 panes` (line ~93) becomes `### The 8 panes`, with an Edit row.
3. `CHANGELOG.md`: under `[Unreleased]` → `### Added`, one entry for the
   Edit pane, one for copy/paste/presets, one for undo/redo, each ending `(#75)`.
4. `TASK_BOARD.md`: move PAR-05/#75 to "Awaiting review", following the
   board's existing row format.
5. `AGENTS.md` and `CLAUDE.md` module maps: add `recipe_edit.py`,
   `presets.py`, `edit_io.py`, `ui/recipe_toolbar.py` and `ui/edit_page.py`,
   one line each, in the style of the existing rows.
   **Verify:** run
   ```bash
   grep -c "Save Edited Copy\|Apply Preset to All Files\|Paste Settings\|Ctrl+Shift+Z" docs/USER_MANUAL.md
   grep -niE "\bAI\b|\bICE\b|infrared|NegaFix|SRDx|GANE|AACO" studio/recipe_edit.py studio/presets.py studio/edit_io.py studio/ui/recipe_toolbar.py studio/ui/edit_page.py
   ```
   The first prints 4 or more; the second prints nothing.
6. Commit `docs: Edit pane, presets and undo/redo in the manual, changelog and task board (issue #75)`.

### B9: Acceptance and PR (Wave 4, orchestrator)

1. On the feature branch with every block merged, run the full suite and ruff (§0.2).
   **Verify:** all pass; the test count is B0's count plus the new tests.
2. Smoke checks from `AGENTS.md`, on the project host:
   - `timeout 5 python3 -m studio; echo $?` prints `124`, with no `GLib-GIO-CRITICAL` in the output.
   - `timeout 8 ~/.local/bin/densilume ~/Downloads/Test.tiff; echo $?` prints `124` (after `./install.sh`).
3. Manual check with the scanner **unplugged**: open `~/Downloads/Test.tiff`
   with `Ctrl+8` → `Open Files…`, move a slider (the preview changes),
   press Ctrl+Z (it goes back) and Ctrl+Shift+Z (it comes forward), then
   `Save Edited Copy`. Run `sha256sum ~/Downloads/Test.tiff` before and
   after: they match. Reopen the file: the sliders are where you left them.
4. Tick the acceptance criteria against the tests:

   | Acceptance criterion | Test |
   |---|---|
   | Edit an existing TIFF with no scanner, save, reopen: same recipe | `tests/test_edit_io.py` save-then-reopen test; B9 step 3 |
   | A preset on 3 files gives 3 renders and 3 sidecars | `tests/test_edit_io.py` three-file test |
   | Undo/redo restores recipe states exactly | `tests/test_recipe_edit.py` history tests; `tests/test_edit_page.py` undo/redo test |
   | The shortcut-uniqueness test still passes | `tests.test_shortcuts.ShortcutHelpTextTests.test_accelerators_do_not_conflict` |
   | Originals are never modified | byte comparisons in `test_edit_io`, `test_edit_page` |

5. Push and open the PR from `feat/issue-75-edit-workspace` to `main`,
   titled `feat: Edit workspace — edit existing files, copy/paste settings, presets, undo/redo (issue #75)`.
   Put `Closes #75` in the body, paste the table above, and list decision
   E7 for the owner to confirm.
   **Verify:** CI is green on the PR.

---

## 6. Risks to watch

- **The #73 and #74 APIs may differ from §1.** B0 step 3 exists for this.
  Never guess a name; grep for it.
- **The `changed` signal during undo** (§4.5). It is the bug most likely to
  slip past a small model. The B5 test "undo must not clear redo" catches it.
- **Ctrl+Z in a text field.** GTK gives the focused text field its own
  Ctrl+Z first, so the preset-name entry undoes its text, not the recipe.
  That is correct; don't work around it.
- **Big TIFFs.** Load the source and build the proxy base on the worker
  thread, never in a GTK callback.
- **`preview_window.py` is about 2,700 lines** and #73 rewrites much of it.
  B7 touches only the toolbar hookup; anything larger is out of scope.
