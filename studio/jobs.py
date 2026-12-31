"""Scan-job core: the per-exposure pipeline outside the UI (issue #103).

The pipeline that used to live only inside
``studio.ui.preview_window.PreviewWindow._exposure_worker`` — capture
(or multi-pass / multi-sampling), merge, software adjustments and
depth conversion for ONE exposure — runs here, GTK-free, so the job
manager (issue #103) can reuse it:

- :func:`run_exposure` — one exposure end to end; NEVER raises;
- :class:`ScanJob` — a named batch of exposures plus its output
  settings;
- :class:`JobQueue` — a thread-safe list of jobs;
- :func:`run_jobs` — every exposure of every job, with an honest stop
  between items;
- :data:`SCANNER_LOCK` — one scanner user at a time (project rule).
  It is a SESSION lock: ``run_jobs`` holds it for a whole batch and
  the preview window's ``_exposure_worker`` for a whole scan session
  (gaps between exposures included); :func:`run_exposure` takes it for
  a single one-shot exposure.

Original scans are NEVER modified: every software adjustment writes a
NEW ``*_adjusted.tiff`` and the captures stay byte-identical on disk.
Multi-sampling (issue #106) is noise reduction by averaging N
identical passes; multi-pass (issue #46) brightness-shifts a second
pass and merges in software. Scanner calls go through
``studio.acquire`` and every test stubs them.

Issue: https://github.com/NRC2021/densilume/issues/103

Run from the repo root:

    python3 -m unittest tests.test_jobs -v
"""

import copy
import errno
import os
import re
import string
import threading
from dataclasses import dataclass, field, replace
from pathlib import Path

from PIL import Image

from . import acquire, depth, hdr, icc, layouts, metadata, ops, recipe, render
from .export import (
    batch_base_name,
    reserve_batch_index,
    sanitize_batch_name,
)

#: One scanner user at a time (project rule): a SESSION lock —
#: ``run_jobs`` holds it for a whole batch and ``_exposure_worker`` for
#: a whole scan session; ``run_exposure`` for one one-shot exposure. A
#: call that finds it held returns :data:`SCANNER_BUSY_ERROR` and scans
#: nothing.
SCANNER_LOCK = threading.Lock()

#: The honest error a locked-out caller gets back.
SCANNER_BUSY_ERROR = "The scanner is busy with another scan"

#: Every key ``ScanJob.output`` carries, with its default (issue #103).
OUTPUT_DEFAULTS = {
    "dir": ".",
    "depth": "8",
    "batch_name": "",
    "resolution": 400,
    "source": "Flatbed",
    "film_type": None,
    "working_space": "srgb",
}


def source_bounds(source):
    """Source-aware scan-area bounds for mm clamping (never hardcoded).

    ``TPU_MAX_X_MM``/``TPU_MAX_Y_MM`` for the Transparency Unit,
    ``PLATEN_MAX_X_MM``/``PLATEN_MAX_Y_MM`` otherwise — the same seam
    as ``PreviewWindow._source_bounds``.
    """
    if source == "Transparency Unit":
        return (acquire.TPU_MAX_X_MM, acquire.TPU_MAX_Y_MM)
    return (acquire.PLATEN_MAX_X_MM, acquire.PLATEN_MAX_Y_MM)


def single_frame_output_pattern(directory, base):
    """One-frame ``acquire.scan_frames`` output pattern for a base name.

    ``scan_frames`` validates that its ``output_pattern`` contains an
    ``{index}`` field — ``acquire._frame_output_path`` formats the frame
    number into it and inserts the ``_pN`` pass suffix before the
    extension. One exposure per call means the frame number is always
    1, while the naming seam (issues #105/#106) fixes the files at
    ``<base>.tiff`` / ``<base>_pN.tiff`` — so the ``{index}`` field must
    render to NOTHING. ``{index!s:.0s}`` does exactly that: ``str(1)``
    truncated to zero characters (a format spec's precision is a
    string's maximum length). The pattern therefore passes
    ``scan_frames``' validation and the pass files land precisely on
    the naming seam, with no renaming step.

    The folder and base name are escaped for ``str.format`` (issue
    #215): a ``{`` or ``}`` in either is doubled, so it comes out of
    the format call exactly as the user wrote it.
    """
    def escaped(text):
        return str(text).replace("{", "{{").replace("}", "}}")

    return os.path.join(escaped(directory), "{index!s:.0s}" + escaped(base) + ".tiff")


def _changes_nothing(op):
    """True for a recipe op that leaves every pixel as it is."""
    return ops.is_measurement_only(op["op"]) or ops.get(op["op"]).is_identity(
        {key: value for key, value in op.items() if key not in ("op", "v")}
    )


def _get_scan_recipe(exposure):
    """``(recipe, is_whole)``: what a scan of ``exposure`` renders, and how.

    The exposure's whole recipe without the ``extra_ops`` that change
    nothing: measuring points (issue #299) and a tool that only holds a
    value so far, like a custom hue with its sliders at 0 (issue #179).
    They stay with the exposure and in its sidecar, but they are no
    adjustment. Each op is judged in the merged recipe, because an extra
    op can hold only half of a tool: a ``sharpen`` one has the radius
    while the exposure's own key has the amount. The six settings are
    never left out here; ``recipe.exposure_to_recipe`` decides on those.

    ``is_whole`` is True when an extra op does change pixels, so the
    recipe is rendered at once. ValueError on invalid settings.
    """
    full = recipe.exposure_full_recipe(exposure)
    extra_ids = {op["op"] for op in exposure.get("extra_ops") or ()}
    kept = [
        op for op in full.ops if op["op"] not in extra_ids or not _changes_nothing(op)
    ]
    scan_recipe = replace(full, ops=kept)
    return scan_recipe, any(op["op"] in extra_ids for op in kept)


def adjustment_steps(exposure):
    """Names of the software adjustments ``exposure`` sets, in order.

    Derived from the exposure's whole edit recipe
    (``recipe.exposure_full_recipe``: its six settings, issue #71, plus
    its ``extra_ops``, issue #158, without the extra ones that change
    nothing, issue #179), so it always matches
    :func:`apply_exposure_adjustments`. The order is
    ``ops.CANONICAL_ORDER``: smart heal -> white balance -> film
    profile -> levels -> curves -> grain reduction -> sharpen, and so
    on. ``levels`` counts only when it differs from the identity
    ``(0, 1.0, 255)`` or sets R/G/B values, so an untouched exposure
    sets NO adjustments and NO ``_adjusted`` file is produced for it.
    Raises ValueError on invalid settings.
    """
    scan_recipe, _is_whole = _get_scan_recipe(exposure)
    return ops.step_labels(scan_recipe.ops)


def apply_exposure_adjustments(image, exposure):
    """Apply an exposure's software adjustments; return (image, steps).

    Every scan path calls this: Scan Selected Exposures (also split
    into exposures), Test Scan and Scan Jobs. The exposure becomes its
    whole edit recipe (``recipe.exposure_full_recipe``), rendered by
    ``studio.render.render`` (issue #72):

    - An exposure with NO pixel-changing ``extra_ops`` (only the six
      settings below) renders one op at a time, so this legacy scan
      path keeps its historical rounding between 8-bit steps and stays
      byte-identical to the pre-recipe code
      (``tests/test_exposure_golden.py``). Extra ops that change no
      pixels (the densitometer's points, issue #299; a tool whose
      sliders are all at 0, issue #179) never pick the other path and
      are no step; they still ride in the recipe and its sidecar.
    - An exposure with a pixel-changing extra op (a curve, per-channel
      levels, …, issue #158) renders its whole recipe at once, exactly
      as ``render.render_file`` and the Edit pane do, so the scan
      applies every tool the live preview shows and its sidecar
      reproduces the file.

    Each step runs on a NEW image — the input is never mutated or
    closed (originals are sacred). The six settings, in
    ``ops.CANONICAL_ORDER``:

    1. ``adjust.smart_heal`` when ``heal`` (with ``heal_sensitivity``)
    2. ``adjust.apply_white_balance`` when ``wb_gains``
    3. ``filmprofiles.apply_profile`` when ``profile``
    4. ``adjust.levels`` when ``levels`` differs from ``(0, 1.0, 255)``
    5. ``adjust.reduce_grain`` when ``grain > 0``
    6. ``adjust.unsharp_mask`` when ``sharpen > 0``

    Returns ``(new_image, steps)`` where ``steps`` lists the applied
    steps in order. With NO adjustments set the input image is
    returned alongside ``[]`` and the caller writes NO file. Invalid
    settings raise ValueError before any step runs.

    An op that picks its engine at render time (adaptive contrast's
    local contrast, issue #85) is recorded: a non-empty
    ``{op_id: engine}`` rides on the new image's
    ``info[ops.ENGINES_INFO_KEY]``, as in the live preview, so
    :func:`write_adjusted_outputs` can name it in the file.
    """
    exposure_recipe, is_whole = _get_scan_recipe(exposure)
    if is_whole:
        rendered, steps, engines = render.render_recording(image, exposure_recipe)
        if engines:
            if rendered is image:  # never tag the caller's own image
                rendered = image.copy()
            rendered.info[ops.ENGINES_INFO_KEY] = dict(engines)
        return rendered, steps
    current = image
    steps = []
    for op in exposure_recipe.ops:
        current, applied = render.render(current, recipe.Recipe(ops=[op]))
        steps.extend(applied)
    return current, steps


def write_adjusted_outputs(
    exposure, capture_path, adjusted_image, adjusted_path, steps,
    source_kind="unknown", working_space="srgb",
):
    """Write the capture's recipe sidecar and the ``_adjusted`` TIFF (issue #74).

    The sidecar ``<capture>.densilume.json`` is a NEW file holding the
    exposure's whole recipe (``recipe.exposure_full_recipe``, issue
    #158); the capture is only read (to hash it). It is written when
    ``steps`` is non-empty,
    or when a sidecar from an earlier capture of the same name exists
    (rewritten so it never describes a previous capture). With steps,
    ``adjusted_path`` is written with an ImageDescription naming the
    recipe hash and the capture's dpi (issue #283: the 16/48/64-bit file
    made from it then carries that dpi too; a capture with none gives a
    file with none). When the render recorded engines (see
    :func:`apply_exposure_adjustments`) the description also names them
    as ``render.render_file`` does (``; engines adaptive_contrast=…``,
    issue #85), so a scan that fell back says so in the file. Returns
    ``(sidecar_path_or_None, error_or_None)``; a sidecar failure never
    stops the adjusted file. ``source_kind`` is the sidecar's
    ``source.kind``: the scan's Film Type
    (``recipe.source_kind_for_film_type``, issue #92). The recipe
    records ``working_space`` (issue #108), and when that isn't sRGB the
    ``_adjusted`` TIFF carries its profile, as ``render.render_file``'s
    files do.
    """
    existing = recipe.sidecar_path(capture_path)
    if not steps and not existing.is_file():
        return None, None
    sidecar, error = None, None
    colour = recipe.create_colour(capture_path, working_space)
    try:
        rec = replace(
            recipe.exposure_full_recipe(
                exposure, source=recipe.source_from_file(capture_path, kind=source_kind)
            ),
            colour=colour,
        )
        sidecar = recipe.save_sidecar(rec, capture_path)
    except OSError as exc:
        # Unreadable capture or unwritable folder: keep the adjusted
        # file; its description still names the settings' hash.
        rec = replace(recipe.exposure_full_recipe(exposure), colour=colour)
        error = f"settings not saved: {exc}"
    if steps:
        extra = {}
        dpi = depth.recorded_dpi(capture_path)
        if dpi:
            extra["dpi"] = dpi
        if colour["working"] != "srgb":
            extra["icc_profile"] = icc.get_profile(colour["working"])["bytes"]
        engines = getattr(adjusted_image, "info", {}).get(ops.ENGINES_INFO_KEY)
        adjusted_image.save(
            adjusted_path,
            format="TIFF",
            description=render._with_engines(
                recipe.image_description(rec),
                engines if isinstance(engines, dict) else {},
            ),
            **extra,
        )
    return sidecar, error


def _exposure_result(
    ok=False,
    files=None,
    adjusted=None,
    sidecar=None,
    error=None,
    capture=None,
    summary=None,
    multisample=None,
    multipass=False,
    sidecar_error=None,
    stopped=False,
):
    """One per-exposure record with every key always present.

    The contract keys are ``ok`` / ``files`` / ``adjusted`` / ``sidecar``
    / ``error``; the rest (``capture``, ``summary``, ``multisample``,
    ``multipass``, ``sidecar_error``, ``stopped``) are the session
    detail an aggregator like the preview worker records verbatim.
    """
    return {
        "ok": ok,
        "files": list(files or ()),
        "adjusted": adjusted,
        "sidecar": sidecar,
        "error": error,
        "capture": capture,
        "summary": summary,
        "multisample": multisample,
        "multipass": multipass,
        "sidecar_error": sidecar_error,
        "stopped": stopped,
    }


def busy_result():
    """The per-exposure record of a caller the scanner turned away.

    Same shape as every other record (see :func:`run_exposure`); the
    ``error`` is :data:`SCANNER_BUSY_ERROR` and NOTHING was scanned.
    Sessions use it per item when another session holds
    :data:`SCANNER_LOCK` (issue #103).
    """
    return _exposure_result(error=SCANNER_BUSY_ERROR)


def _run_exposure(exposure, out_dir, base_name, options, stop_check, on_status):
    """One exposure: capture -> merge -> adjust -> depth (issue #103).

    The per-exposure body of ``PreviewWindow._exposure_worker``, kept
    byte-identical: one ``acquire.scan_frame`` call per pass (or one
    ``acquire.scan_frames`` call for multi-sampling), the merge into
    the session's target, the software adjustments to a NEW
    ``<base>_adjusted.tiff`` and the depth conversion. The caller holds
    :data:`SCANNER_LOCK` (a whole session takes it once for its loop —
    ``run_jobs``' batch, the preview worker's session — instead of
    taking and releasing it per exposure). Never raises — every
    failure becomes ``result["error"]`` and one exposure's failure
    never stops the rest. A multi-sampled exposure with no software
    adjustments and a deeper output gets its deep file averaged from
    the passes (``hdr.average_passes_deep``, issue #336); when that
    can't run, it gets the depth conversion as before.
    """
    result = _exposure_result()
    try:
        options = options or {}
        depth_id = options.get("depth") or "8"
        resolution = int(options.get("resolution") or 400)
        source = options.get("source") or "Flatbed"
        film_type = options.get("film_type")
        index = options.get("index", 1)
        total = options.get("total", 1)

        def status(text):
            if on_status is not None:
                on_status(text)

        def stopped_now():
            return stop_check is not None and stop_check()

        if stopped_now():
            result["stopped"] = True
            return result

        mm = layouts.clamp_frames([exposure.get("mm")], source_bounds(source))[0]
        brightness = int(exposure.get("brightness") or 0)
        contrast = int(exposure.get("contrast") or 0)
        multisample = exposure.get("multisample")
        if multisample is not None:
            # Multi-sampling supersedes multi-pass (issue #106)
            # — stale multipass values are hard-ignored.
            multipass = None
        else:
            multipass = exposure.get("multipass")

        final_path = os.path.join(out_dir, f"{base_name}.tiff")
        if depth_id != "8":
            # Same convention as the single-scan flow: the
            # 8-bit product keeps a _capture8 name and the
            # deep file takes the exposure's final name.
            target_path = os.path.join(out_dir, f"{base_name}_capture8.tiff")
        else:
            target_path = final_path

        # When this exposure's scan started (issue #116). A single-pass
        # scan records it beside its own file in acquire.scan_8bit; a
        # merged exposure gets it on the merged file below.
        merged = multisample is not None or multipass is not None
        captured_at = metadata.now_utc() if merged else None

        if multisample is not None:
            # Noise reduction by averaging N identical
            # passes (issue #106): ONE scan_frames call
            # captures all N passes at identical settings
            # (the compact int form when contrast is 0),
            # and the naming seam keeps <base>_p1.._pN.tiff.
            pass_count = int(multisample)
            pass_spec = (
                brightness
                if contrast == 0
                else {"brightness": brightness, "contrast": contrast}
            )
            status(
                f"Scanning exposure {index} of {total} — "
                f"{pass_count} passes for noise reduction…",
            )
            outcome = acquire.scan_frames(
                [mm],
                single_frame_output_pattern(out_dir, base_name),
                passes=tuple(pass_spec for _ in range(pass_count)),
                resolution=resolution,
                source=source,
                film_type=film_type,
                stop_check=stop_check,
            )
            frame = (outcome.get("frames") or [{}])[0]
            if frame.get("error"):
                if (
                    frame["error"] == "cancelled"
                    or outcome.get("stopped")
                ):
                    result["stopped"] = True
                    return result
                result["error"] = f"scan failed: {frame.get('error')}"
                return result
            scanned = list(frame.get("files") or [])
            if len(scanned) != pass_count:
                result["error"] = (
                    f"scan wrote {len(scanned)} of {pass_count} passes"
                )
                return result
        else:
            if multipass is not None:
                pass_paths = (
                    os.path.join(out_dir, f"{base_name}_p1.tiff"),
                    os.path.join(out_dir, f"{base_name}_p2.tiff"),
                )
                pass_settings = (
                    (brightness, contrast),
                    (brightness + int(multipass), contrast),
                )
            else:
                pass_paths = (target_path,)
                pass_settings = ((brightness, contrast),)

            # Honest stop (issue #313): Stop is checked once, before the
            # first pass (above). Once an exposure has started, every
            # pass is scanned and merged; the stop lands before the
            # NEXT exposure, exactly as for single-pass and
            # multi-sampled exposures.
            scanned = []
            for pass_path, (pass_b, pass_c) in zip(pass_paths, pass_settings):
                status(f"Scanning exposure {index} of {total}…")
                acquire.scan_frame(
                    pass_path,
                    mm,
                    pass_b,
                    contrast=pass_c,
                    resolution=resolution,
                    source=source,
                    film_type=film_type,
                )
                scanned.append(pass_path)

        if multisample is not None:
            average = hdr.average_passes(scanned, target_path, mode="mean")
            if not average.get("success"):
                result["error"] = f"merge failed: {average.get('error')}"
                return result
            result["multisample"] = {
                "exposure": index, **(average.get("report") or {})
            }
        elif multipass is not None:
            merge = hdr.merge_passes(scanned, target_path)
            if not merge.get("success"):
                result["error"] = f"merge failed: {merge.get('error')}"
                return result
            result["multipass"] = True

        if merged:
            # The merged file is the exposure's capture: it carries the
            # scan time, and the pass files keep no orphan records.
            for pass_path in scanned:
                if os.path.abspath(pass_path) != os.path.abspath(target_path):
                    metadata.discard_record(pass_path)
            metadata.record_capture_time(target_path, captured_at)

        # Software adjustments (issue #55) — NEW file, the
        # capture is never modified.
        adjusted_path = None
        steps = []
        with Image.open(target_path) as im:
            im.load()
            adjusted_image, steps = apply_exposure_adjustments(im, exposure)
        if steps:
            adjusted_path = os.path.join(out_dir, f"{base_name}_adjusted.tiff")
        sidecar, sidecar_error = write_adjusted_outputs(
            exposure,
            target_path,
            adjusted_image,
            adjusted_path or os.path.join(out_dir, f"{base_name}_adjusted.tiff"),
            steps,
            source_kind=recipe.source_kind_for_film_type(film_type),
            working_space=options.get("working_space") or "srgb",
        )
        result["capture"] = target_path
        result["sidecar"] = sidecar
        result["adjusted"] = adjusted_path
        result["sidecar_error"] = sidecar_error
        pipeline_input = adjusted_path or target_path

        output_path = pipeline_input
        if depth_id != "8":
            conversion = None
            if (
                multisample is not None
                and not steps
                and depth_id in hdr.DEEP_DEPTHS
            ):
                # Issue #336: the deep output keeps the precision the
                # average measured, made from the passes themselves.
                # Adjusted exposures, and any run where that can't be
                # done (no venv), get today's upconversion below.
                conversion = hdr.average_passes_deep(scanned, final_path, depth_id)
            if not (conversion or {}).get("success"):
                conversion = depth.convert_depth(pipeline_input, final_path, depth_id)
            if not conversion.get("success"):
                result["error"] = (
                    f"depth conversion failed: "
                    f"{conversion.get('error')} — the 8-bit "
                    f"capture is preserved at {target_path}"
                )
                return result
            output_path = final_path

        summary = (
            f"exposure {index}: brightness {brightness:+d}, "
            f"contrast {contrast:+d}"
        )
        if multisample is not None:
            summary += (
                f", noise reduction: averaged {pass_count} passes"
            )
        elif multipass is not None:
            summary += f", multi-pass offset {int(multipass):+d}"
        if steps:
            summary += ", adjustments: " + ", ".join(steps)
        result["ok"] = True
        result["files"] = [output_path]
        result["summary"] = summary
    except Exception as exc:  # one failure never stops the rest
        result["error"] = str(exc)
    return result


def run_exposure(exposure, out_dir, base_name, options, stop_check=None, on_status=None):
    """Scan ONE exposure to its own files; NEVER raises (issue #103).

    The per-exposure body of ``PreviewWindow._exposure_worker``:
    capture (one ``acquire.scan_frame`` per pass, or one
    ``acquire.scan_frames`` multi-sampling call), merge, software
    adjustments to a NEW ``<base_name>_adjusted.tiff`` and depth
    conversion. ``exposure`` is the canvas exposure dict (mm box,
    brightness/contrast, multi-pass / multi-sampling, adjustments) and
    is never mutated; ``options`` carries ``"depth"``, ``"resolution"``,
    ``"source"``, ``"film_type"``, ``"working_space"`` (issue #108) and
    the optional narration counters ``"index"`` / ``"total"``. ``stop_check`` is honest: it is checked
    once, before the first pass; once the exposure has started, all its
    passes are scanned and merged (multi-pass and multi-sampling alike,
    issue #313) — an exposure is never left half-done and a file being
    written is never cut. ``on_status`` gets the plain narration
    strings.

    Takes :data:`SCANNER_LOCK` for the single exposure — one-shot
    callers get mutual exclusion for free. A caller that already runs
    inside a session (which holds :data:`SCANNER_LOCK` for its whole
    loop) must call :func:`_run_exposure` instead, or the call deadlocks
    on the non-reentrant lock. When the lock is already held the call
    scans nothing and returns :func:`busy_result`. Returns one record
    per exposure with the contract keys ``ok`` (bool), ``files`` (the
    kept output files routed onward), ``adjusted`` (the ``_adjusted``
    TIFF or None), ``sidecar`` (the recipe sidecar or None) and
    ``error`` (the plain failure sentence or None), plus the session
    detail ``capture``, ``summary``, ``multisample``, ``multipass``,
    ``sidecar_error`` and ``stopped``.

    Issue: https://github.com/NRC2021/densilume/issues/103
    """
    if not SCANNER_LOCK.acquire(blocking=False):
        return busy_result()
    try:
        return _run_exposure(exposure, out_dir, base_name, options, stop_check, on_status)
    finally:
        SCANNER_LOCK.release()


@dataclass
class ScanJob:
    """One named scan job: exposures plus where they land (issue #103).

    ``exposures`` is stored as a DEEP COPY — later edits to the caller's
    list or dicts never change the job. ``output`` always carries
    exactly the keys of :data:`OUTPUT_DEFAULTS` (``dir``, ``depth``,
    ``batch_name``, ``resolution``, ``source``, ``film_type``,
    ``working_space``); missing
    ones fall back to those defaults. Malformed input raises ValueError.
    """

    name: str
    exposures: list
    output: dict = field(default_factory=dict)

    def __post_init__(self):
        if not isinstance(self.name, str) or not self.name.strip():
            raise ValueError("a job needs a non-empty name")
        try:
            items = list(self.exposures)
        except TypeError as exc:
            raise ValueError(f"job exposures must be iterable: {exc}") from exc
        for item in items:
            if not isinstance(item, dict):
                raise ValueError("every exposure must be a dict")
        self.exposures = copy.deepcopy(items)
        if self.output is None:
            self.output = {}
        if not isinstance(self.output, dict):
            raise ValueError("job output must be a dict")
        self.output = {
            key: self.output.get(key, default)
            for key, default in OUTPUT_DEFAULTS.items()
        }


class JobQueue:
    """A thread-safe list of :class:`ScanJob` (issue #103).

    ``add`` appends one job, ``remove`` drops the first equal job and
    says whether it did, ``list`` returns a snapshot copy and ``clear``
    empties the queue. Every method takes the same lock, so two
    producer threads can share one queue.
    """

    def __init__(self):
        self._lock = threading.Lock()
        self._jobs = []

    def add(self, job):
        """Append ``job``; raises ValueError when it is not a ScanJob."""
        if not isinstance(job, ScanJob):
            raise ValueError("JobQueue holds ScanJob entries only")
        with self._lock:
            self._jobs.append(job)

    def remove(self, job):
        """Drop the first entry equal to ``job``; True when one went."""
        with self._lock:
            for index, entry in enumerate(self._jobs):
                if entry == job:
                    del self._jobs[index]
                    return True
            return False

    def list(self):
        """A snapshot copy of the queued jobs (safe to iterate)."""
        with self._lock:
            return list(self._jobs)

    def clear(self):
        """Drop every queued job."""
        with self._lock:
            self._jobs.clear()


#: Swaps the case of ASCII letters only, for the folder case check (#285).
_ASCII_CASE_SWAP = str.maketrans(
    string.ascii_lowercase + string.ascii_uppercase,
    string.ascii_uppercase + string.ascii_lowercase,
)


def _folder_ignores_case(directory, names=None):
    """Whether ``directory`` treats names differing only in case as one (#285).

    exFAT and FAT drives, NTFS mounted without case and casefolded ext4
    folders do; most Linux folders do not. ``names`` is the folder's
    listing, read here when not given.

    The check is read-only and never writes into the folder. It takes
    the first listed name holding an ASCII letter and looks that name up
    with those letters' case swapped. When the lookup finds a file the
    listing does not hold, the folder folded the case: it ignores case.
    Not found, or listed too (both spellings exist, which only a
    case-sensitive folder allows), and it does not. An empty or missing
    folder, or one with no lettered names, says no: nothing in it can
    collide with a new name. Never raises.

    The naming helpers below all ask this one function, so tests stub it
    (mounting a real case-insensitive folder needs root).
    """
    if names is None:
        try:
            names = _listing(directory)
        except OSError:
            return False
    for name in names:
        swapped = name.translate(_ASCII_CASE_SWAP)
        if swapped == name:
            continue
        if swapped in names:
            return False
        try:
            os.lstat(os.path.join(directory, swapped))
        except OSError:
            return False
        return True
    return False


def _name_key(directory, names):
    """How two names compare in ``directory`` (issue #285).

    Casefolded when the folder ignores letter case
    (:func:`_folder_ignores_case`), so ``Roll_exposure01.tiff`` takes
    ``roll_exposure01``'s name there; exact otherwise, so a
    case-sensitive folder keeps ``roll`` and ``Roll`` apart as before.
    """
    if _folder_ignores_case(directory, names):
        return str.casefold
    return str


def _listing(directory):
    """``directory``'s entry names, as a list (raises ``OSError``)."""
    return [entry.name for entry in Path(directory).iterdir()]


def _existing_batch_index(out_dir, batch_name):
    """Highest batch index already on disk for ``batch_name`` (issue #103).

    ``export.reserve_batch_index`` stays a PURE counter (it must); the
    filesystem awareness lives here, in the reservation step that
    feeds it. A named batch's numbering never restarts at 001 while
    its earlier outputs are still on disk, so the seed is the highest
    ``<name>_(\\d+)`` found in ``out_dir``. Both spellings of the name
    count — the one ``batch_base_name`` writes (the name as given) and
    the sanitised one the preview session writes — and every auxiliary
    product (``_pN``, ``_capture8``, ``_adjusted``, sidecars) counts
    through its base's index. Returns 0 when nothing matches. On a
    folder that ignores letter case, ``Gig_001.tiff`` counts for batch
    ``gig`` too (issue #285, :func:`_name_key`).
    """
    directory = Path(out_dir)
    if not directory.is_dir():
        return 0
    names = _listing(directory)
    key = _name_key(directory, names)
    prefixes = [batch_name]
    cleaned = sanitize_batch_name(batch_name)
    if cleaned and cleaned != batch_name:
        prefixes.append(cleaned)
    pattern = re.compile(
        r"^(?:%s)_(\d+)" % "|".join(re.escape(key(name)) for name in prefixes)
    )
    highest = 0
    for name in names:
        match = pattern.match(key(name))
        if match:
            highest = max(highest, int(match.group(1)))
    return highest


def seed_batch_counter(store, batch_name, out_dir):
    """Move ``batch_name``'s stored counter past ``out_dir`` (issue #193).

    The Scan page and the Preview window reserve batch indices from a
    stored counter (``Settings.reserve_batch_index``, or a plain dict
    without settings). Scan Jobs keeps its own count, and a settings
    reset forgets it, so before reserving they call this: the counter
    jumps to the highest ``<batch>_NNN`` already in ``out_dir``
    (:func:`_existing_batch_index`), exactly as :func:`run_jobs` seeds
    its own. It never moves backwards. ``store`` is a ``Settings``
    (``get``/``set``) or a plain counters dict.
    """
    existing = _existing_batch_index(out_dir, batch_name)
    if isinstance(store, dict):
        if existing > int(store.get(batch_name, 0) or 0):
            store[batch_name] = existing
        return
    counters = dict(store.get("batch_counters") or {})
    if existing > int(counters.get(batch_name, 0) or 0):
        counters[batch_name] = existing
        store.set("batch_counters", counters)


def _base_taken(out_dir, base):
    """Whether ``base`` already has output files in ``out_dir`` (issue #103).

    EVERY product one exposure writes counts — ``<base>.tiff``,
    ``<base>_capture8.tiff``, ``<base>_adjusted.tiff``, ``<base>_pN.tiff``
    and the recipe sidecars — so a base is handed out only when none of
    them exists (originals are never overwritten). On a folder that
    ignores letter case a product whose name differs only in case counts
    too (issue #285, :func:`_name_key`).
    """
    directory = Path(out_dir) / Path(base).parent
    if not directory.is_dir():
        return False
    names = _listing(directory)
    key = _name_key(directory, names)
    prefix = key(Path(base).name)
    for name in names:
        name = key(name)
        if name.startswith(prefix + ".") or name.startswith(prefix + "_"):
            return True
    return False


def _file_exists(path):
    """Whether ``path`` exists, in any letter case its folder ignores (#285).

    ``Path.exists`` already finds ``Roll.tiff`` for ``roll.tiff`` on a
    folder that ignores case; this asks :func:`_folder_ignores_case` as
    well, so every naming helper follows the same rule. A folder that
    cannot be listed falls back to ``Path.exists`` alone.
    """
    path = Path(path)
    if path.exists():
        return True
    try:
        names = _listing(path.parent)
    except OSError:
        return False
    key = _name_key(path.parent, names)
    wanted = key(path.name)
    return any(key(name) == wanted for name in names)


def _first_free_exposure_index(out_dir, job_name, start):
    """First ``<job_name>_exposureNN`` number with no files yet (#103).

    Scans forward from ``start``, so one call never hands the same
    base to two items (``start`` walks past each name it hands out).
    """
    nn = start
    while _base_taken(out_dir, f"{job_name}_exposure{nn:02d}"):
        nn += 1
    return nn


def free_scan_paths(chosen, depth_id, reuse_chosen=False):
    """``(scan_path, final_path)`` for one Start Scan without a batch name (#286).

    ``chosen`` is the file picked in the Scan pane's save dialog. At
    depth ``"8"`` the scan writes ``chosen`` itself; at a deeper depth
    the 8-bit capture goes to ``<stem>_capture8.tiff`` beside it and the
    deep file takes ``chosen``. With ``reuse_chosen`` (the first scan
    after the dialog, which already asked before replacing) or while
    neither file exists, those are the paths. Otherwise the scan takes
    the first free ``<stem>_NNN`` base (``batch_base_name``, from 002),
    with its ``_capture8`` companion on the same base, so a repeat scan
    never overwrites an earlier one and a pair never mixes two scans.
    A base counts as taken when any of its products exists
    (:func:`_base_taken`, the issue #103 rule). On a folder that ignores
    letter case, ``Roll.tiff`` takes ``roll.tiff``'s name (issue #285).
    """
    chosen = Path(chosen)
    folder = chosen.parent
    suffix = chosen.suffix or ".tiff"

    def paths(base):
        final = folder / f"{base}{suffix}"
        scan = final if depth_id == "8" else folder / f"{base}_capture8.tiff"
        return str(scan), str(final)

    scan, final = paths(chosen.stem)
    if reuse_chosen or not (_file_exists(scan) or _file_exists(final)):
        return scan, final
    index = 2
    while _base_taken(folder, batch_base_name(chosen.stem, index)):
        index += 1
    return paths(batch_base_name(chosen.stem, index))


def _prepare_output_dir(out_dir):
    """Create ``out_dir`` and prove it can take new files (issue #216).

    ``mkdir(exist_ok=True)`` succeeds on an existing read-only folder,
    so the folder must also be writable and searchable for this user;
    otherwise ``PermissionError`` is raised. Raises ``OSError`` when
    the folder cannot be created (drive unplugged, parent read-only,
    a file standing in its place).
    """
    directory = Path(out_dir)
    directory.mkdir(parents=True, exist_ok=True)
    if not os.access(directory, os.W_OK | os.X_OK):
        raise PermissionError(errno.EACCES, "Permission denied", str(directory))


def run_jobs(jobs, stop_check=None, progress=None) -> list:
    """Run every exposure of every job; return their records (issue #103).

    Holds :data:`SCANNER_LOCK` for the whole batch — every exposure,
    the gaps between them included — so a concurrent scanner session
    cannot slip in between frames; a second caller gets
    ``[busy_result()]`` and scans nothing. The stop
    is honest and checked BETWEEN exposures (a file being written is
    never cut): the results collected so far come back. One
    exposure's failure is recorded and the rest continue — so is a
    job whose output folder cannot be prepared (it cannot be created,
    read or written): each of its exposures gets an error record,
    nothing is scanned for it, and the run goes on with the next job (issue
    #216). ``progress``
    is called after each exposure as ``progress(done, total, result)``.

    Output names NEVER overwrite: a named batch continues after the
    highest index already on disk (the pure counter is seeded from
    what exists), and the plain ``<job>_exposureNN`` path takes the
    first base with no output files — so a second run over the same
    jobs writes new files and leaves the first run's byte-identical.
    """
    if not SCANNER_LOCK.acquire(blocking=False):
        return [busy_result()]
    try:
        results = []
        all_jobs = list(jobs or ())
        total = sum(len(job.exposures) for job in all_jobs)
        done = 0
        counters = {}
        for job in all_jobs:
            out_dir = str(job.output["dir"])
            batch_name = job.output["batch_name"]
            # A folder that cannot be prepared (drive unplugged, parent
            # or folder read-only) fails THIS job's exposures only,
            # before the scanner is touched; the run goes on with the
            # next job (issue #216). Every job is prepared, batch name
            # or not.
            job_error = None
            try:
                _prepare_output_dir(out_dir)
                if batch_name:
                    # Seed the counter past everything already on disk
                    # so two runs never share an index (issue #103).
                    existing = _existing_batch_index(out_dir, batch_name)
                    if existing > counters.get(batch_name, 0):
                        counters[batch_name] = existing
            except (OSError, ValueError) as exc:
                job_error = f"output folder not ready: {exc}"
            next_index = 1
            for nn, exposure in enumerate(job.exposures, start=1):
                if stop_check is not None and stop_check():
                    return results
                error = job_error
                if error is None:
                    try:
                        if batch_name:
                            # Named batch (issue #105): one persistent
                            # index per exposure, reserved at write time.
                            base_name = batch_base_name(
                                batch_name,
                                reserve_batch_index(counters, batch_name),
                            )
                        else:
                            # Never assume 01 is free: an earlier run
                            # may own it (issue #103).
                            next_index = _first_free_exposure_index(
                                out_dir, job.name, next_index
                            )
                            base_name = f"{job.name}_exposure{next_index:02d}"
                            next_index += 1
                    except (OSError, ValueError) as exc:
                        # An unreadable folder fails this exposure,
                        # never the run (issue #216).
                        error = f"output name not chosen: {exc}"
                if error is not None:
                    result = _exposure_result(error=error)
                else:
                    result = _run_exposure(
                        exposure,
                        out_dir,
                        base_name,
                        {
                            "depth": job.output["depth"],
                            "resolution": job.output["resolution"],
                            "source": job.output["source"],
                            "film_type": job.output["film_type"],
                            "working_space": job.output["working_space"],
                            "index": nn,
                            "total": len(job.exposures),
                        },
                        stop_check,
                        None,
                    )
                results.append(result)
                done += 1
                if progress is not None:
                    progress(done, total, result)
        return results
    finally:
        SCANNER_LOCK.release()
