# Plan: issue #74 (PAR-04): persist recipes as sidecars; export manifests record them

- Issue: https://github.com/NRC2021/densilume/issues/74
- Parent: #70, milestone M0. Plan `docs/plans/silverfast-parity.md` §3.1. ADR-0011.
- Depends on: #71 (PAR-01). Its code is in PR #123 (`feat/issue-71-recipe-op-registry`), which
  is **not merged** as of 2026-12-01.
- Written 2026-12-01 against `main` at `24d2c30` plus the PR #123 branch.
- The code in Blocks A and B was dry-run on 2026-12-01 against PR #123's `studio/` in a scratch
  copy. Every assertion in the A4 and B6 test tables passed, and ruff was clean. The GTK code in
  Blocks C and D has not been run; CI is its first check.
- Reader: an orchestration agent that runs the blocks below as parallel work items. Every step
  names its file, a grep anchor, the code to write and a verify command. Line numbers drift once
  PR #123 merges, so **find each location with the grep anchor, not the line number.**

## 0. Facts every block relies on

1. After PR #123, `studio/recipe.py` has a `Recipe` dataclass with fields `ops`, `source`,
   `output` and `app`, plus `Recipe.from_dict`, `Recipe.to_dict`, `load(path)`,
   `save(recipe, path)` (refuses any path that does not end in `.json`; writes atomically),
   `source_from_file(path, kind="unknown")` and `exposure_to_recipe(exposure, source=None)`.
   Constructing a `Recipe` with no arguments (`Recipe()`) gives the default recipe: no ops.
2. After PR #123, `studio/ops/__init__.py` has `step_labels(ops)`, which returns the step names
   (`"smart heal"`, `"white balance"`, `"film profile"`, `"levels"`, `"grain reduction"`,
   `"sharpen"`).
3. The op parameter names are: `defect_repair.sensitivity` (float), `neutral.gains` (a list of 3
   floats), `film_look.profile` (str) and `film_look.strength` (float), `levels.black` (int),
   `levels.mid` (float) and `levels.white` (int), `grain.strength` (int), and
   `sharpen.amount` (float).
4. The preview window's exposure dict holds these software keys, with these defaults: `heal`
   False, `heal_sensitivity` 50, `wb_gains` None, `profile` None, `levels` `(0, 1.0, 255)`,
   `grain` 0 and `sharpen` 0.0 (`studio/ui/preview_canvas.py`, grep `"heal_sensitivity": 50`).
5. The scan workers in `studio/ui/preview_window.py` (`_exposure_worker` and
   `_split_exposure_worker`) write the capture to `target_path`. The capture file is one of
   these:
   - `<base>.tiff` (8-bit);
   - `<base>_capture8.tiff` (deep output; the depth-converted file then takes `<base>.tiff`);
   - the crop (split mode).

   When an exposure has adjustments, the worker also writes `<base>_adjusted.tiff`.
6. Scan & Archive (`_archive_scans`) calls `export_scan(original_path=scan_path, ...)`, where
   `scan_path` is whichever file was routed: the `_adjusted.tiff`, the deep `<base>.tiff`, or
   the plain capture. `export_scan` therefore has to find the sidecar from any of these names.
   The lookup rule (§1, `sidecar_candidates`) handles this.
7. Toasts: the Preview window uses `self._toast(title)`, and the Convert page uses
   `_notify(self, title)` (`studio/ui/convert_page.py`, grep `def _notify`).
8. Tests:
   - **On Windows** (this worktree), only the pure modules can run, through an ephemeral
     Pillow env:
     `uv run --no-project --with pillow python -m unittest tests.test_recipe -v`
     (checked on 2026-12-01: `tests.test_icc` passes this way).
   - **GUI tests** (`tests.test_preview_window`, and the new `tests.test_recipe_reopen`) run only
     on the Linux host (`xvfb-run -a python3 -m unittest tests.test_preview_window -v`) or in CI.
     On Windows they skip through `GTK_AVAILABLE`. **A skip is not a pass**: for those blocks,
     the PR's CI run is the verification.
9. Lint, the same rules CI uses: `ruff check --select E9,F401,F821,F823 studio/ tests/`. On
   Windows: `uv run --no-project --with ruff ruff check --select E9,F401,F821,F823 studio/ tests/`.

## Design decisions (made here; change them only on the owner's word)

| # | Decision | Why |
|---|---|---|
| D1 | The sidecar name is the capture's **full** file name plus `.densilume.json`. Example: `roll_exposure01.tiff.densilume.json`. | Same convention as darktable's `x.tiff.xmp`. `x.tif` and `x.tiff` can never collide. `recipe.save`'s `.json` rule still holds. |
| D2 | The sidecar sits beside the **capture** (`target_path`), not beside the `_adjusted` or deep file. To find it, the loader tries `<name>`, then `<name minus _adjusted>`, then `<base>_capture8<ext>`. | The issue says "`<capture>.densilume.json`". Convert, Library and Export usually receive the adjusted or deep file, not the capture. |
| D3 | The recipe hash is the SHA-256 of canonical JSON: `json.dumps(recipe.to_dict(), sort_keys=True, separators=(",", ":"), ensure_ascii=False)` encoded as UTF-8. The manifest and the TIFF ImageDescription use this same hash. | It is the same before and after a save/load round trip, and it doesn't depend on whitespace. The manifest also records `file_sha256` for the archived copy's bytes. |
| D4 | A scan writes a sidecar only when the exposure has adjustments (`steps` non-empty). **Exception:** when a sidecar already sits at that path, it is rewritten, even with no ops. | Follows the issue's scope. The rewrite stops a sidecar from an earlier scan with the same file name from describing the new capture. |
| D5 | Missing or corrupt sidecar: `load_sidecar` never raises. It returns the default recipe and a status. **Corrupt:** a toast everywhere. **Missing:** a toast only on the Preview window's explicit `Load Settings from Capture…`. Convert and Library show "None saved" in their row or status instead, because most TIFFs have no sidecar and a toast on every open would be noise. | Meets the acceptance criterion without spamming toasts. **Owner may prefer a toast on missing everywhere.** Flag it in the PR. |
| D6 | Reopening in the **Preview window** means a new `Load Settings from Capture…` button. It applies a capture's sidecar to the selected exposure. Explicit save is a new `Save Settings to Capture` button. It is enabled once that exposure has been scanned in this session, and writes the exposure's current settings to that capture's sidecar. | Before this issue, the Preview window had no path that reopens a capture. Opening an existing file for editing is PAR-05 (#75); it is not built here. |
| D7 | Reopening in **Convert** (including "Open With" and a Library double-click, both of which go through `ConvertPage.set_input_path`) loads the sidecar and shows it in a new `Saved settings` row. Adapters still get the untouched file: the recipe is shown, not applied. **Library** adds the same summary to its status line. | Adapters are black boxes (ADR-0005). Rendering a recipe is PAR-02 and PAR-05. |
| D8 | `source.kind` is written as `"unknown"`. `app` is left unset. | No film-type mapping is guessed. Leaving `app` unset adds no new version string to bump at release. |
| D9 | The sidecar's `source.sha256` is **not** checked on load. | Hashing a large TIFF on the GUI thread would freeze the window. This is follow-up material for PAR-05. |
| D10 | A sidecar that fails to save is recorded in the session errors as `settings not saved: <reason>`. The scan and the `_adjusted.tiff` still land on disk. | One failure never loses a scan (the project's isolation rule). |

## Work blocks and order

```
Wave 0 (gate)        G  - #71 merged, branch rebased
Wave 1 (sequential)  A  - pure recipe sidecar API      studio/recipe.py, tests/test_recipe.py
Wave 2 (parallel)    B  - export archives the sidecar  studio/export.py, tests/test_export_recipe.py
                     C  - scan writes + Save/Load      studio/ui/preview_window.py, tests/test_preview_window.py
                     D  - Convert + Library reopen     studio/ui/convert_page.py, studio/ui/library_page.py,
                                                       tests/test_recipe_reopen.py
                     E  - docs                         docs/USER_MANUAL.md, CHANGELOG.md, TASK_BOARD.md
Wave 3 (sequential)  F  - integrate, full suite, PR
```

No two blocks in wave 2 edit the same file, so their branches merge without conflicts. B, C and
D import only the API that A adds. E needs only the UI strings fixed in this plan.

**Agent suitability.** A, B and E suit a 7–9B local model: pure code and exact strings. D is
small GTK work. **C is the hardest block**: two background-thread workers, GLib idle callbacks
and a file chooser. Give it to a stronger agent (for example Claude Sonnet or Opus), or have a
stronger agent review it before merging.

---

## Block G: gate (do this first, once)

G1. Check that #71 is closed.
`gh issue view 71 --json state --jq .state`
**Pass:** prints `CLOSED`. If it prints `OPEN`, stop: nothing below may start (issue #74,
"Depends on").

G2. Rebase this branch onto the new `main`.
`git fetch origin && git rebase origin/main`
**Verify:** `git log --oneline -1 origin/main` is an ancestor of HEAD, and
`git ls-files studio/recipe.py studio/ops/__init__.py` prints both paths.

G3. Check that the API in §0 items 1–3 exists unchanged.
`grep -n "^def exposure_to_recipe\|^def source_from_file\|^def save\|^def load\|^class Recipe" studio/recipe.py`
and `grep -n "^def step_labels" studio/ops/__init__.py`
**Pass:** all six names print. If any name changed in PR #123's review, update this plan's code
snippets before starting A.

G4. Create the work branch: `git switch -c feat/issue-74-recipe-sidecars`.
Each wave-2 block branches from it once A is committed:
`feat/issue-74-recipe-sidecars-<block letter>`.

---

## Block A: pure sidecar API (`studio/recipe.py`, `tests/test_recipe.py`)

A1. Open `studio/recipe.py`. Under the line `_HASH_CHUNK = 1 << 20` (the constants block), add:

```python
#: Appended to the capture's FULL file name: ``x.tiff`` -> ``x.tiff.densilume.json``.
SIDECAR_SUFFIX = ".densilume.json"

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
```

A2. At the end of `studio/recipe.py`, add these functions. Write them exactly as shown.

```python
def recipe_hash(recipe):
    """SHA-256 of the recipe's canonical JSON (sorted keys, no spaces).

    Stable across a save/load round trip; the export manifest and the
    ``_adjusted.tiff`` ImageDescription both name this hash (issue #74).
    """
    if not isinstance(recipe, Recipe):
        raise ValueError(f"recipe_hash needs a Recipe, got {recipe!r}")
    text = json.dumps(
        recipe.to_dict(), sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sidecar_path(capture_path):
    """The sidecar beside ``capture_path``: its full name + SIDECAR_SUFFIX."""
    text = str(capture_path) if capture_path is not None else ""
    if not text:
        raise ValueError("sidecar_path needs a capture path")
    if text.endswith(SIDECAR_SUFFIX):
        raise ValueError(f"{text!r} is already a recipe sidecar")
    return Path(text + SIDECAR_SUFFIX)


def sidecar_candidates(image_path):
    """Sidecar paths that may hold ``image_path``'s recipe, best first.

    1. the file's own sidecar;
    2. for ``<base>_adjusted<ext>``, the capture ``<base><ext>``'s sidecar;
    3. ``<base>_capture8<ext>``'s sidecar (deep outputs keep the 8-bit
       capture under that name).
    """
    path = Path(image_path)
    stem, suffix = path.stem, path.suffix
    base = stem[: -len("_adjusted")] if stem.endswith("_adjusted") else stem
    names = [path.name, f"{base}{suffix}", f"{base}_capture8{suffix}"]
    candidates = []
    for name in names:
        candidate = sidecar_path(path.with_name(name))
        if candidate not in candidates:
            candidates.append(candidate)
    return candidates


def find_sidecar(image_path):
    """The first existing candidate sidecar for ``image_path``, or None."""
    for candidate in sidecar_candidates(image_path):
        if candidate.is_file():
            return candidate
    return None


def save_sidecar(recipe, capture_path):
    """Write ``recipe`` beside ``capture_path``; return the sidecar Path.

    A NEW ``.json`` file: the capture itself is never opened for writing.
    """
    return save(recipe, sidecar_path(capture_path))


def load_sidecar(image_path):
    """Load ``image_path``'s sidecar recipe. NEVER raises.

    Returns a dict:
    ``status`` is ``"loaded"``, ``"missing"`` or ``"corrupt"``;
    ``recipe`` (the default ``Recipe()`` unless loaded);
    ``path`` (the sidecar Path, or None when missing);
    ``hash`` (``recipe_hash`` of ``recipe``);
    ``message`` (why a corrupt sidecar was rejected, else None).
    """
    found = None
    try:
        found = find_sidecar(image_path) if image_path else None
        if found is not None:
            loaded = load(found)
            return {
                "status": "loaded",
                "recipe": loaded,
                "path": found,
                "hash": recipe_hash(loaded),
                "message": None,
            }
        status, message = "missing", None
    except (OSError, ValueError, TypeError) as exc:
        status, message = "corrupt", str(exc)
    default = Recipe()
    return {
        "status": status,
        "recipe": default,
        "path": found,
        "hash": recipe_hash(default),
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
        elif name == "film_look":
            if op["strength"] != 1.0:
                raise ValueError(
                    f"film look strength {op['strength']} has no Preview-window control"
                )
            values["profile"] = op["profile"]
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
        f"Densilume Studio adjusted output; recipe {SCHEMA} "
        f"sha256:{recipe_hash(recipe)}"
    )
```

A3. In the module docstring of `studio/recipe.py`, change the sentence "persistence beside
captures is PAR-04" to say that sidecars are written by `save_sidecar` and read by
`load_sidecar` (issue #74). Append `Issue: https://github.com/NRC2021/densilume/issues/74`
under the existing issue line.

A4. In `tests/test_recipe.py`, append a class `SidecarTests(unittest.TestCase)` at the end of the
file, before any `if __name__ == "__main__":` block. Use `tempfile.mkdtemp()` for scratch space
and `shutil.rmtree` in `tearDown`. Write these tests, one method each:

| Test | Arrange / act | Assert |
|---|---|---|
| `test_sidecar_path_appends_suffix` | `sidecar_path("/x/a.tiff")` | `== Path("/x/a.tiff.densilume.json")` |
| `test_sidecar_path_rejects_empty_and_sidecar` | `""`, `None`, `"a.tiff.densilume.json"` | each raises `ValueError` |
| `test_candidates_for_adjusted_and_deep` | `sidecar_candidates("/d/r_exposure01_adjusted.tiff")` | names are `r_exposure01_adjusted.tiff.densilume.json`, `r_exposure01.tiff.densilume.json`, `r_exposure01_capture8.tiff.densilume.json`, in that order |
| `test_save_load_round_trip_equal_recipe` | write an 8×8 RGB TIFF `cap.tiff`; `r = exposure_to_recipe({"levels": (10, 1.4, 240), "sharpen": 1.0, "heal": True}, source=source_from_file(cap))`; `save_sidecar(r, cap)`; `got = load_sidecar(cap)` | `got["status"] == "loaded"`, `got["recipe"].to_dict() == r.to_dict()`, `got["hash"] == recipe_hash(r)` |
| `test_capture_bytes_unchanged_by_save` | read `cap.tiff` bytes before `save_sidecar` and after | the bytes are equal (the standing "originals" requirement) |
| `test_adjusted_name_finds_capture_sidecar` | save the sidecar for `cap.tiff`; call `load_sidecar(tmp / "cap_adjusted.tiff")` (the file need not exist) | `status == "loaded"` |
| `test_missing_sidecar_gives_defaults` | `load_sidecar(cap)` with no sidecar | `status == "missing"`, `recipe.ops == []`, `path is None` |
| `test_corrupt_sidecar_gives_defaults` | three cases written to `cap.tiff.densilume.json`: the text `{not json`; `{"schema":"other/9","ops":[]}`; bytes `b"\xff\xfe"` | each gives `status == "corrupt"`, `recipe.ops == []`, a non-empty `message`, and nothing raises |
| `test_hash_stable_and_sensitive` | the same recipe saved and loaded | the hash is unchanged; changing `sharpen` from 1.0 to 1.1 changes the hash; the hash matches `[0-9a-f]{64}` |
| `test_recipe_to_exposure_round_trip_matrix` | for each exposure in a list of at least 6 dicts (each op on its own, all of them together, and `{}`): `r = exposure_to_recipe(e)` | `exposure_to_recipe(recipe_to_exposure(r)).to_dict() == r.to_dict()` |
| `test_recipe_to_exposure_defaults` | `recipe_to_exposure(Recipe())` | `== EXPOSURE_DEFAULTS` |
| `test_recipe_to_exposure_rejects_partial_film_look` | `Recipe(ops=[{"op": "film_look", "v": 1, "profile": <first id>, "strength": 0.5}])` | `ValueError`. Get the first id from `studio.filmprofiles.PROFILES[0]["id"]`. |
| `test_describe_and_image_description` | a recipe with levels and sharpen | `describe(...) == "levels, sharpen"`; `describe(Recipe()) == "no adjustments"`; `image_description(r)` contains `"sha256:" + recipe_hash(r)` |

Update the test file's opening docstring to name issue #74 as well.

A5. **Verify:**
`uv run --no-project --with pillow python -m unittest tests.test_recipe -v`
**Pass:** `OK`, no failures. On Linux, run `python3 -m unittest tests.test_recipe -v` instead.
Then run the lint from §0 item 9. **Pass:** `All checks passed!`

A6. Commit: `feat: recipe sidecar save/load/find and recipe hash (issue #74)`. Push the branch.
Wave 2 starts from this commit.

---

## Block B: export archives the sidecar (`studio/export.py`, `tests/test_export_recipe.py`)

B1. In `studio/export.py`, add the import `from . import recipe as recipes` below
`from .icc import embed_icc_profile`. (The module is named `recipes` so it never shadows a
local `recipe` variable.)

B2. In `export_scan`, add `"recipe_path": None,` to the `result = {...}` dict, after
`"positive_path": None,`. Also add `recipe_path: archived sidecar path or None` to the docstring's
"Returns" line.

B3. In `export_scan`, find the anchor `result["original_path"] = str(original_dest)`. Directly
**after** the `if positive_dest is not None:` line and the assignment that follows it, insert:

```python
    # The capture's edit recipe (issue #74): archive the sidecar beside
    # the original and record its hash. A missing sidecar records null;
    # an unreadable one is noted and NOT archived — never a failure.
    recipe_entry = None
    loaded = recipes.load_sidecar(str(original))
    if loaded["status"] == "loaded":
        sidecar_dest = out_dir / loaded["path"].name
        sidecar_file_hash = _archive_copy(loaded["path"], sidecar_dest, errors)
        if sidecar_file_hash is None:
            return result
        result["recipe_path"] = str(sidecar_dest)
        recipe_entry = {
            "status": "archived",
            "schema": recipes.SCHEMA,
            "sha256": loaded["hash"],
            "steps": recipes.describe(loaded["recipe"]),
            "sidecar_path": str(loaded["path"]),
            "archived_as": sidecar_dest.name,
            "file_sha256": sidecar_file_hash,
        }
    elif loaded["status"] == "corrupt":
        recipe_entry = {
            "status": "unreadable",
            "schema": None,
            "sha256": None,
            "steps": None,
            "sidecar_path": str(loaded["path"]),
            "archived_as": None,
            "file_sha256": None,
            "note": (
                f"The settings sidecar could not be read ({loaded['message']}); "
                "it was not archived."
            ),
        }
```

B4. In the `manifest = {...}` literal, add `"recipe": recipe_entry,` after
`"selected_positive": selected_positive_entry,`.

B5. Update the module docstring (top of `studio/export.py`) and `export_scan`'s docstring with one
sentence: "When the original has a recipe sidecar (`<capture>.densilume.json`, issue #74), it is
copied into the archive and the manifest's `recipe` entry records its schema and hash."

B6. Create `tests/test_export_recipe.py`. It opens with a docstring naming issue #74 and the
command `python3 -m unittest tests.test_export_recipe -v`. It is headless: no GTK import. Write
one class, `ExportRecipeTests(unittest.TestCase)`, with a `tempfile.mkdtemp()` scratch folder.
Helper: write an 8×8 RGB TIFF `scan.tiff`, then save a sidecar for it with
`recipes.save_sidecar(recipes.exposure_to_recipe({"levels": (10, 1.2, 240)}, source=recipes.source_from_file(scan)), scan)`.

| Test | Assert |
|---|---|
| `test_sidecar_archived_and_manifest_records_hash` | `export_scan(original_path=scan, output_dir=out)` succeeds; `out / "scan.tiff.densilume.json"` exists; `manifest["recipe"]["sha256"] == recipes.recipe_hash(recipe)`; `manifest["recipe"]["schema"] == "densilume.recipe/1"`; `manifest["recipe"]["file_sha256"]` equals the SHA-256 of the archived sidecar's bytes; `result["recipe_path"]` is that path |
| `test_original_and_sidecar_byte_identical_after_export` | the bytes of `scan.tiff` and of its sidecar are equal before and after `export_scan` |
| `test_adjusted_original_finds_capture_sidecar` | copy `scan.tiff` to `scan_adjusted.tiff` and export the adjusted file. The manifest's `recipe.status == "archived"`, and the archive holds `scan.tiff.densilume.json` |
| `test_no_sidecar_records_null` | with no sidecar, `manifest["recipe"] is None`, `success` is True, and the archive has no `*.densilume.json` |
| `test_corrupt_sidecar_noted_not_archived` | write `{bad` to the sidecar. `success` is True; `manifest["recipe"]["status"] == "unreadable"`; no `*.densilume.json` in the archive; the source sidecar's bytes are unchanged |

B7. **Verify:**
`uv run --no-project --with pillow python -m unittest tests.test_export_recipe tests.test_icc -v`
**Pass:** `OK`. `test_icc` is included to show the existing `export_scan` tests still pass. Then
run the lint.

B8. Commit: `feat: export archives the recipe sidecar; manifest records its hash (issue #74)`.

---

## Block C: scan writes sidecars; Save/Load in the Preview window (`studio/ui/preview_window.py`, `tests/test_preview_window.py`)

This block is the hardest for a small model; see "Agent suitability" above.

C1. **Module helper.** In `studio/ui/preview_window.py`, directly after the function
`apply_exposure_adjustments` (grep `^def apply_exposure_adjustments`), add:

```python
def write_adjusted_outputs(exposure, capture_path, adjusted_image, adjusted_path, steps):
    """Write the capture's recipe sidecar and the ``_adjusted`` TIFF (issue #74).

    The sidecar ``<capture>.densilume.json`` is a NEW file; the capture
    is only read (to hash it). It is written when ``steps`` is non-empty,
    or when a sidecar from an earlier capture of the same name exists
    (rewritten so it never describes a previous capture). With steps,
    ``adjusted_path`` is written with an ImageDescription naming the
    recipe hash. Returns ``(sidecar_path_or_None, error_or_None)``; a
    sidecar failure never stops the adjusted file.
    """
    existing = recipe.sidecar_path(capture_path)
    if not steps and not existing.is_file():
        return None, None
    sidecar, error = None, None
    try:
        rec = recipe.exposure_to_recipe(
            exposure, source=recipe.source_from_file(capture_path)
        )
        sidecar = recipe.save_sidecar(rec, capture_path)
    except OSError as exc:
        # Unreadable capture or unwritable folder: keep the adjusted
        # file; its description still names the settings' hash.
        rec = recipe.exposure_to_recipe(exposure)
        error = f"settings not saved: {exc}"
    if steps:
        adjusted_image.save(
            adjusted_path, format="TIFF", description=recipe.image_description(rec)
        )
    return sidecar, error
```

(`recipe` is already imported in this file after PR #123. Check with
`grep -n "^from \.\. import" studio/ui/preview_window.py`, which should list `recipe`.)

C2. **`_exposure_worker`.** Find this block (grep `Software adjustments (issue #55) — NEW file,
the`):

```python
                    if steps:
                        adjusted_path = os.path.join(
                            out_dir, f"{base}_adjusted.tiff"
                        )
                        adjusted_image.save(adjusted_path, format="TIFF")
```

Replace it with:

```python
                    if steps:
                        adjusted_path = os.path.join(
                            out_dir, f"{base}_adjusted.tiff"
                        )
                    _sidecar, sidecar_error = write_adjusted_outputs(
                        exposure,
                        target_path,
                        adjusted_image,
                        adjusted_path or os.path.join(out_dir, f"{base}_adjusted.tiff"),
                        steps,
                    )
                    if sidecar_error:
                        errors.append((nn, sidecar_error))
                    captures.append((exposure, target_path))
```

Then add `captures = []` next to `multisample_reports = []` at the top of the method. Add
`"captures": captures,` to **both** info dicts that the method passes to
`_exposure_session_done`: the session-error one and the final one.

C3. **`_split_exposure_worker`.** Make the same replacement in its block (grep
`# Software adjustments (issue #55) — NEW` inside `_split_exposure_worker`; there the save call
is `adjusted_image.save(\n adjusted_path, format="TIFF"\n )`). The capture is `target_path`.
Add `captures = []` with the other per-session lists at the top, and add `"captures": captures,`
to both info dicts.

C4. **Remember each exposure's capture** (on the main thread). In `_exposure_session_done`
(grep `def _exposure_session_done`), add these lines directly after
`self._set_session_ui(False)`:

```python
        for exposure, capture in info.get("captures") or ():
            exposure["capture_path"] = capture  # for Save Settings (issue #74)
        self._update_exposure_settings()
```

C5. **Buttons.** In `_build_sidebar`, find `self._settings_group.add(self._wb_row)`. Directly
after it, add:

```python
        # --- saved settings (issue #74) ---------------------------------
        self._recipe_row = Adw.ActionRow(title="Saved settings")
        self._recipe_row.set_subtitle("Scan this exposure to save its settings")
        self._save_recipe_button = Gtk.Button(label="Save Settings to Capture")
        self._save_recipe_button.set_valign(Gtk.Align.CENTER)
        self._save_recipe_button.set_tooltip_text(
            "Write this exposure's settings to a .densilume.json file beside "
            "its last capture (the capture itself is never modified)"
        )
        _set_accessible_label(self._save_recipe_button, "Save settings to capture")
        self._save_recipe_button.connect("clicked", self._on_save_recipe)
        self._recipe_row.add_suffix(self._save_recipe_button)
        self._load_recipe_button = Gtk.Button(label="Load Settings from Capture…")
        self._load_recipe_button.set_valign(Gtk.Align.CENTER)
        self._load_recipe_button.set_tooltip_text(
            "Apply the settings saved beside an earlier capture to this exposure"
        )
        _set_accessible_label(self._load_recipe_button, "Load settings from capture")
        self._load_recipe_button.connect("clicked", self._on_load_recipe_clicked)
        self._recipe_row.add_suffix(self._load_recipe_button)
        self._settings_group.add(self._recipe_row)
```

C6. **Keep the row in sync.** In `_update_exposure_settings`, add these lines at the end of the
method (after `self._update_wb_row(exposure)`):

```python
        capture = exposure.get("capture_path")
        self._save_recipe_button.set_sensitive(bool(capture))
        self._recipe_row.set_subtitle(
            f"Last capture: {Path(capture).name}"
            if capture
            else "Scan this exposure to save its settings"
        )
```

In the `if exposure is None:` branch of the same method, add
`self._save_recipe_button.set_sensitive(False)` before its `return`.

C7. **Handlers.** Add these methods directly after `_on_wb_reset` (grep `def _on_wb_reset`):

```python
    def _on_save_recipe(self, button):
        """Save Settings to Capture (issue #74): a NEW sidecar file."""
        exposure = self._selected_exposure()
        capture = exposure.get("capture_path") if exposure else None
        if not capture:
            return
        try:
            rec = recipe.exposure_to_recipe(
                exposure, source=recipe.source_from_file(capture)
            )
            recipe.save_sidecar(rec, capture)
        except (OSError, ValueError) as exc:
            self._toast(f"Settings could not be saved: {exc}")
            return
        self._toast(f"Settings saved beside {Path(capture).name}")

    def _on_load_recipe_clicked(self, button):
        """Pick a capture whose saved settings to apply (issue #74)."""
        dialog = Gtk.FileChooserNative(
            title="Choose a capture with saved settings",
            action=Gtk.FileChooserAction.OPEN,
            transient_for=self,
        )
        image_filter = Gtk.FileFilter()
        image_filter.set_name("TIFF captures")
        image_filter.add_pattern("*.tiff")
        image_filter.add_pattern("*.tif")
        dialog.add_filter(image_filter)
        dialog.connect("response", self._on_load_recipe_chosen)
        self._load_dialog = dialog  # keep a reference while it is open
        dialog.show()

    def _on_load_recipe_chosen(self, dialog, response):
        path = None
        if response == Gtk.ResponseType.ACCEPT and dialog.get_file() is not None:
            path = dialog.get_file().get_path()
        dialog.destroy()
        self._load_dialog = None
        if path:
            self.apply_saved_settings(path)

    def apply_saved_settings(self, image_path):
        """Apply ``image_path``'s sidecar to the selected exposure.

        A missing or unreadable sidecar falls back to the default
        settings with a toast; it never raises (issue #74).
        """
        exposure = self._selected_exposure()
        if exposure is None:
            return
        name = Path(image_path).name
        loaded = recipe.load_sidecar(image_path)
        try:
            values = recipe.recipe_to_exposure(loaded["recipe"])
        except ValueError as exc:
            loaded = {"status": "corrupt", "message": str(exc)}
            values = dict(recipe.EXPOSURE_DEFAULTS)
        exposure.update(values)
        self._update_exposure_settings()
        if loaded["status"] == "loaded":
            self._toast(f"Settings loaded from {name}")
        elif loaded["status"] == "missing":
            self._toast(f"No saved settings for {name} — using defaults")
        else:
            self._toast(f"Saved settings for {name} could not be read — using defaults")
```

C8. **Tests** (append to `tests/test_preview_window.py`). Add a new class at the end of the file,
before any `if __name__` block:

```python
class RecipeSidecarScanTests(_DisplayTestCase):
    """Issue #74: scans leave recipe sidecars; Save/Load in the Preview window."""

    setUp = ScanSessionTests.setUp
    tearDown = ScanSessionTests.tearDown
    install_scan_stub = ScanSessionTests.install_scan_stub
    install_convert_stub = ScanSessionTests.install_convert_stub
    make_window = ScanSessionTests.make_window
    add_exposure = ScanSessionTests.add_exposure
    run_session = ScanSessionTests.run_session
```

No decorator is needed: `_DisplayTestCase.setUpClass` skips the class on its own when there is
no GTK or display, and `ScanSessionTests` relies on the same thing. The class attributes borrow
`ScanSessionTests`' plain functions, so its tests do **not** run twice. Do not subclass
`ScanSessionTests`. Add `from studio import recipe as recipe_module` to the imports if it is not
already there. To select exposure `i`, call `window._canvas.set_selected(i)`
(`studio/ui/preview_canvas.py`, grep `def set_selected`). Then write these tests:

| Test | Arrange / act | Assert |
|---|---|---|
| `test_scan_with_adjustments_leaves_sidecar_that_reloads_equal` | stub the scan; one exposure with `levels=(10, 1.5, 250), sharpen=1.0, heal=True`; `run_session` | `tmp/"roll_exposure01.tiff.densilume.json"` exists. `recipe_module.load_sidecar(tmp/"roll_exposure01.tiff")["recipe"].to_dict() == recipe_module.exposure_to_recipe(<the same settings>, source=recipe_module.source_from_file(tmp/"roll_exposure01.tiff")).to_dict()`. **This is acceptance criterion 1.** |
| `test_capture_byte_identical_with_sidecar` | same | the capture's md5 equals `self.scan_calls[0]["md5"]` |
| `test_adjusted_tiff_description_names_recipe_hash` | same | `Image.open(adjusted).tag_v2.get(270)` contains `"sha256:" + load_sidecar(capture)["hash"]` |
| `test_no_adjustments_no_sidecar` | one exposure with no settings | no `*.densilume.json` in `tmp` |
| `test_stale_sidecar_rewritten_without_ops` | before the scan, write `tmp/"roll_exposure01.tiff.densilume.json"` holding a levels recipe; scan an exposure with no settings | that sidecar now loads with `recipe.ops == []` |
| `test_deep_output_sidecar_beside_capture8` | set `depth_id` to `"16"` in `window.set_scan_config` (copy `make_window`'s config with `depth_id` changed) plus `install_convert_stub`; the exposure has `sharpen=1.0` | `roll_exposure01_capture8.tiff.densilume.json` exists, and `load_sidecar(tmp/"roll_exposure01.tiff")["status"] == "loaded"` |
| `test_capture_path_recorded_and_save_enabled` | after a scan, `window._canvas.set_selected(0)` | `window._canvas.exposures[0]["capture_path"]` equals the capture path, and `window._save_recipe_button.get_sensitive()` is True |
| `test_save_settings_writes_sidecar` | after the scan, set `exposure["sharpen"] = 2.0`; call `window._on_save_recipe(None)` | the sidecar reloads with a sharpen op whose `amount == 2.0`; the capture's bytes are unchanged |
| `test_apply_saved_settings_restores_exposure` | save a sidecar for an 8×8 TIFF holding levels `(10, 1.4, 240)`; add an exposure, select it, call `window.apply_saved_settings(tiff)` | `exposure["levels"] == (10, 1.4, 240)`; a toast was recorded (patch `window._toast` with a list's `append`) and the toast text starts with `"Settings loaded from"` |
| `test_apply_saved_settings_corrupt_falls_back` | the sidecar text is `{bad`; the exposure starts with `sharpen=3.0` | no exception; `exposure["sharpen"] == 0.0`; the toast contains `"could not be read — using defaults"`. **This is acceptance criterion 3.** |
| `test_apply_saved_settings_missing_falls_back` | no sidecar | the toast starts with `"No saved settings for"` |

C9. **Verify** (Linux host or CI only; on Windows these tests skip):
`xvfb-run -a python3 -m unittest tests.test_preview_window -v`
**Pass:** `OK`. Every pre-existing test still passes. `ScanAndArchiveTests` lists archive
folders, so check that it still expects exactly `[<base>.tiff, export_manifest.json]` for
exposures with no adjustments. It should, because no sidecar is written for them.
On Windows, the minimum check is
`uv run --no-project --with pillow python -c "import ast,sys; ast.parse(open('studio/ui/preview_window.py',encoding='utf-8').read())"`
plus the lint.

C10. Commit: `feat: scans write recipe sidecars; Save/Load settings in the preview window (issue #74)`.

---

## Block D: Convert and Library reopen (`studio/ui/convert_page.py`, `studio/ui/library_page.py`, `tests/test_recipe_reopen.py`)

D1. In `studio/ui/convert_page.py`, add `from .. import recipe` directly above the line
`from ..adapters import get_all_adapters`.

D2. In `_build_ui`, find `input_frame.add(self._input_row)`. Directly after it, add:

```python
        # Saved settings for the input (issue #74): shown, not applied —
        # converters always receive the untouched file.
        self._recipe_row = Adw.ActionRow(
            title="Saved settings",
            subtitle="None saved — defaults",
        )
        self._recipe_row.set_tooltip_text(
            "Settings saved beside this capture (.densilume.json); "
            "converters receive the untouched file"
        )
        input_frame.add(self._recipe_row)
```

D3. Add this method directly after `set_input_path`:

```python
    def _show_saved_settings(self, path):
        """Load the input's recipe sidecar and show it (issue #74).

        Never raises: a missing sidecar reads "None saved — defaults";
        an unreadable one also raises a toast.
        """
        loaded = recipe.load_sidecar(path) if path else None
        if loaded is None or loaded["status"] == "missing":
            self._recipe_row.set_subtitle("None saved — defaults")
        elif loaded["status"] == "loaded":
            self._recipe_row.set_subtitle(
                f"{recipe.describe(loaded['recipe'])} "
                f"(recipe {loaded['hash'][:12]})"
            )
        else:
            self._recipe_row.set_subtitle("Unreadable — defaults")
            _notify(
                self,
                f"Saved settings for {Path(path).name} could not be read "
                "— using defaults",
            )
        return loaded
```

D4. In `set_input_path`, after the line `self._input_row.set_subtitle(path)`, add
`self._show_saved_settings(path)`. In `_on_clear_input`, add
`self._recipe_row.set_subtitle("None saved — defaults")` at the end.

D5. In `studio/ui/library_page.py`, add `from .. import recipe` directly after the line
`from pathlib import Path`. In `_on_file_activated`, replace
`self._status_label.set_text(f"Selected: {path}")` with:

```python
            loaded = recipe.load_sidecar(path)
            if loaded["status"] == "loaded":
                saved = f"saved settings: {recipe.describe(loaded['recipe'])}"
            elif loaded["status"] == "corrupt":
                saved = "saved settings unreadable — defaults"
            else:
                saved = "no saved settings"
            self._status_label.set_text(f"Selected: {path} — {saved}")
```

D6. Create `tests/test_recipe_reopen.py`. Copy the GTK guard from `tests/test_preview_window.py`:
the function `_gtk_available()` and the line `GTK_AVAILABLE = _gtk_available()` (grep
`GTK_AVAILABLE =`). Import the page **inside** `setUp`, or behind `if GTK_AVAILABLE:`, so the
file still imports on a machine without GTK. The docstring names issue #74 and the command
`xvfb-run -a python3 -m unittest tests.test_recipe_reopen -v`. Write one class,
`ConvertReopenTests`, decorated with `@unittest.skipUnless(GTK_AVAILABLE, ...)`. Build
`ConvertPage(settings=Settings(path=tmp / "settings.json"))` and patch `studio.ui.convert_page._notify`
with `mock.patch`.

| Test | Assert |
|---|---|
| `test_open_with_sidecar_shows_settings` | an 8×8 TIFF plus a levels sidecar; `page.set_input_path(str(tiff))`; the row subtitle starts with `"levels (recipe "` |
| `test_open_without_sidecar_says_none` | the subtitle is `"None saved — defaults"`, and `_notify` was not called |
| `test_open_corrupt_sidecar_toasts_and_never_crashes` | the sidecar is `{bad`; no exception; the subtitle is `"Unreadable — defaults"`; `_notify` was called once with text containing `"could not be read — using defaults"` |
| `test_open_adjusted_file_finds_capture_sidecar` | the sidecar sits beside `scan.tiff`; open `scan_adjusted.tiff`; the subtitle shows the recipe |
| `test_input_file_untouched` | the TIFF's bytes are equal before and after `set_input_path` |

D7. **Verify** (Linux or CI): `xvfb-run -a python3 -m unittest tests.test_recipe_reopen tests.test_open_with -v`
**Pass:** `OK`. `test_open_with` is included because "Open With" routes through `set_input_path`.
On Windows: run the lint, then
`uv run --no-project --with pillow python -m unittest tests.test_recipe_reopen -v`.
**Pass on Windows:** every test is reported as skipped and none errors.

D8. Commit: `feat: Convert and Library show a capture's saved settings (issue #74)`.

---

## Block E: docs (`docs/USER_MANUAL.md`, `CHANGELOG.md`, `TASK_BOARD.md`)

The manual quotes UI strings verbatim. Use exactly these:
`Saved settings`, `Save Settings to Capture`, `Load Settings from Capture…`,
`Scan this exposure to save its settings`, `Last capture: <name>`, `None saved — defaults`,
`Unreadable — defaults`, `Settings saved beside <name>`, `Settings loaded from <name>`,
`No saved settings for <name> — using defaults`,
`Saved settings for <name> could not be read — using defaults`,
`Settings could not be saved: <reason>`, and `settings not saved: <reason>` (a scan-session error).

E1. `docs/USER_MANUAL.md`:
- Under `### The preview window (`Preview`)`, add a subsection `#### Saved settings (recipes)`.
  It explains the following:
  - The `<capture>.densilume.json` sidecar is written beside the capture when an exposure with
    adjustments is scanned. It is a new file, and the capture is never modified.
  - The two buttons and their toasts.
  - The `_adjusted.tiff` ImageDescription names the recipe hash.
- Search the manual for wording that says per-exposure values are never persisted
  (`grep -n "never persisted\|NOT persisted\|not saved" docs/USER_MANUAL.md`) and correct it.
- Under the Convert section (or `### Opening scans from the file manager`), describe the
  `Saved settings` row: settings are shown, and converters still receive the untouched file.
- Under `### What the archive contains` and `### What the manifest records`, add the sidecar
  copy and the manifest's `recipe` entry: `status`, `schema`, `sha256` (the canonical recipe
  hash), `steps`, `archived_as`, `file_sha256`, or `null` when there is no sidecar.

E2. `CHANGELOG.md`: under `## [Unreleased]` → `### Added`, add one bullet
`- **Recipe sidecars** (GitHub #74, PAR-04): …` summarising the points above, in the style of
the neighbouring bullets.

E3. `TASK_BOARD.md`: add PAR-04 / #74 under `## In progress` (it moves to `## Completed` at
merge, per the project's update rules).

E4. **Verify:** `grep -c "Save Settings to Capture" docs/USER_MANUAL.md` prints ≥ 1, and
`grep -n "#74" CHANGELOG.md TASK_BOARD.md` prints a line from each file.

E5. Commit: `docs: recipe sidecars in the manual, changelog and task board (issue #74)`.

---

## Block F: integrate and open the PR (sequential, last)

F1. Merge the B, C, D and E branches into `feat/issue-74-recipe-sidecars` (in any order; their
files don't overlap). **Verify:** `git diff --name-only origin/main...HEAD` lists only these
files: `studio/recipe.py`, `studio/export.py`, `studio/ui/preview_window.py`,
`studio/ui/convert_page.py`, `studio/ui/library_page.py`, `tests/test_recipe.py`,
`tests/test_export_recipe.py`, `tests/test_preview_window.py`, `tests/test_recipe_reopen.py`,
`docs/USER_MANUAL.md`, `CHANGELOG.md`, `TASK_BOARD.md` and this plan.

F2. Run the standing-requirement greps. **Pass:** each command below prints nothing.
- `git diff origin/main...HEAD -- studio | grep -iE "^\+.*\b(AI|ICE|infrared|NegaFix|SRDx|GANE|AACO)\b"`
- `git diff origin/main...HEAD -- studio | grep -E "^\+.*import (numpy|cv2)"`

F3. Run the full suite, exactly as CI does (Linux host):
`ruff check --select E9,F401,F821,F823 studio/ tests/ && xvfb-run -a python3 -m unittest discover -s tests -v`
**Pass:** ruff clean and `OK`. Without a Linux host, push and treat CI as this step.

F4. Run the smoke checks (Linux host):
`timeout 5 python3 -m studio; echo $?` prints `124` with no `GLib-GIO-CRITICAL`, and
`timeout 8 ~/.local/bin/densilume ~/Downloads/Test.tiff; echo $?` prints `124`.

F5. Push and open the PR: title `feat: persist recipes as sidecars; export manifests record them
(PAR-04, issue #74)`. The body says `Closes #74`, lists the acceptance criteria with the test
that covers each (A4 round trip and C8 for criterion 1, B6 for criterion 2, A4/C8/D6 corrupt
tests for criterion 3), and calls out decisions D5 and D6 for the owner.

## Acceptance-criteria trace

| Criterion | Covered by |
|---|---|
| A stubbed scan with adjustments leaves a sidecar that reloads to an equal recipe | C8 `test_scan_with_adjustments_leaves_sidecar_that_reloads_equal`; A4 `test_save_load_round_trip_equal_recipe` |
| Export archives the sidecar, the manifest carries its hash, the original stays byte-identical | B6 `test_sidecar_archived_and_manifest_records_hash`, `test_original_and_sidecar_byte_identical_after_export` |
| Missing or corrupt sidecar → defaults + toast, never crashes | A4 `test_missing_…`/`test_corrupt_…`; C8 `test_apply_saved_settings_corrupt_falls_back`/`_missing_…`; D6 `test_open_corrupt_sidecar_toasts_and_never_crashes` |
| Standing: originals never modified | A4 `test_capture_bytes_unchanged_by_save`, B6, C8 `test_capture_byte_identical_with_sidecar`, D6 `test_input_file_untouched` |
| `_adjusted.tiff` ImageDescription names the recipe hash | C8 `test_adjusted_tiff_description_names_recipe_hash` |

## Out of scope (later issues)

- Rendering a recipe onto an existing file, and an edit workspace: PAR-05 (#75).
- Checking `source.sha256` against the capture on load (D9).
- Mapping the scan's film type to `source.kind` (D8).
- Sidecars for Queue or Convert outputs. Adapter outputs keep their `<adapter>_manifest.json`.
