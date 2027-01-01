"""Issue #112 (PAR-64): raw archive — the ACCEPTANCE tests.

Headless and scanner-free: no GTK import, no converter tool runs.
These are the acceptance tests for issue #112's raw-archive core
(``studio/raw_archive.py``): archive an untouched capture plus its
settings, verify it, open it, and prove that neither the archive nor
the original is ever written to (decision D9) — with the
"byte-identical re-render" criterion checked as a pixel fingerprint
over mode, size and raw 8-bit pixel bytes (decision D8).

``RenderReopenTests`` covers issue #194: a re-edit render's sidecar
names the archived capture, so the render reopens as itself.

``SixteenBitGreyFingerprintTests`` covers issue #289: a 16-bit grey
capture is fingerprinted from its real tones, the manifest records the
fingerprint version, and every other input keeps today's fingerprint.

Issue: https://github.com/NRC2021/densilume/issues/112
Issue: https://github.com/NRC2021/densilume/issues/194
Issue: https://github.com/NRC2021/densilume/issues/289

Run from the repo root:

    python3 -m unittest tests.test_raw_archive -v
"""

import hashlib
import json
import os
import shutil
import struct
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from PIL import Image  # noqa: E402

from studio import depth  # noqa: E402
from studio import recipe as recipes  # noqa: E402
from studio.export import MANIFEST_NAME  # noqa: E402
from studio.raw_archive import (  # noqa: E402
    FINGERPRINT_VERSION,
    FINGERPRINT_VERSION_KEY,
    NO_SETTINGS_NOTE,
    OPENED_NOTE,
    export_raw_archive,
    fingerprint_version,
    open_archive,
    render_fingerprint,
    verify_archive,
)
from studio.render import render, render_file  # noqa: E402

_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None


def make_scratch_dir() -> Path:
    return Path(tempfile.mkdtemp(prefix="pn-raw-archive-", dir=_SCRATCH_BASE)).resolve()


def snapshot_tree(root: Path) -> dict:
    """``{relative path: file bytes}`` for every file under ``root``."""
    return {
        file_path.relative_to(root).as_posix(): file_path.read_bytes()
        for file_path in sorted(root.rglob("*"))
        if file_path.is_file()
    }


def recipe_with_source(recipe, path):
    """``recipe`` with a fresh source block for ``path`` (the D9 render)."""
    return recipes.Recipe(
        ops=list(recipe.ops),
        source=recipes.source_from_file(path),
        output=recipe.output,
        app=recipe.app,
    )


class RawArchiveAcceptanceTests(unittest.TestCase):
    """The acceptance tests for issue #112's raw archive."""

    def setUp(self):
        self.tmp = make_scratch_dir()
        self.scan = self.tmp / "scan.tiff"
        pixels = Image.new("RGB", (16, 12))
        for y in range(12):
            for x in range(16):
                pixels.putpixel((x, y), (x * 12, y * 16, (x + y) * 6))
        pixels.save(self.scan, format="TIFF")
        self.out = self.tmp / "archive"
        self.recipe = recipes.exposure_to_recipe(
            {"levels": (10, 1.2, 240), "sharpen": 0.25},
            source=recipes.source_from_file(self.scan),
        )

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def save_sidecar(self):
        """The scan's settings sidecar, as an adjusted capture writes it."""
        return recipes.save_sidecar(self.recipe, self.scan)

    def archive(self):
        return export_raw_archive(str(self.scan), str(self.out))

    def render_outside(self, capture, recipe):
        """The decision D9 re-edit: render beside the archive, never in it."""
        renders = self.tmp / "archive_renders"
        render_path = renders / "scan_edited.tiff"
        result = render_file(capture, recipe, str(render_path))
        self.assertTrue(result["success"], result.get("error"))
        saved = recipe_with_source(recipe, render_path)
        recipes.save_sidecar(saved, render_path)
        return render_path

    # -- acceptance: archive, verify, fingerprint (D8) ------------------

    def test_acceptance_archive_verifies_and_fingerprint_matches_manifest(self):
        self.save_sidecar()
        result = self.archive()
        self.assertTrue(result["ok"], result["message"])
        manifest = json.loads((self.out / MANIFEST_NAME).read_text())
        self.assertEqual(manifest["mode"], "raw-archive")
        self.assertEqual(manifest["options"], {"mode": "raw-archive"})
        self.assertEqual(
            set(manifest["checksums"]), {"scan.tiff", "scan.tiff.densilume.json"}
        )
        self.assertNotIn(MANIFEST_NAME, manifest["checksums"])
        self.assertEqual(
            set(manifest["render_fingerprint"]),
            {"sha256", "mode", "size", "steps", "engines"},
        )

        verified = verify_archive(str(self.out))
        self.assertTrue(verified["ok"], verified["errors"])
        self.assertEqual(Path(verified["capture"]), self.out / "scan.tiff")

        # Decision D8: the "byte-identical re-render" criterion is the
        # pixel fingerprint — the same for the original and for the
        # byte-identical archived copy.
        self.assertEqual(
            manifest["render_fingerprint"],
            render_fingerprint(self.scan, self.recipe),
        )
        self.assertEqual(
            manifest["render_fingerprint"],
            render_fingerprint(self.out / "scan.tiff", self.recipe),
        )

    def test_acceptance_one_flipped_byte_fails_verification_with_clear_error(self):
        self.save_sidecar()
        result = self.archive()
        self.assertTrue(result["ok"], result["message"])
        capture = self.out / "scan.tiff"
        data = bytearray(capture.read_bytes())
        data[len(data) // 2] ^= 0x01
        capture.write_bytes(bytes(data))

        verified = verify_archive(str(self.out))
        self.assertFalse(verified["ok"])
        self.assertEqual(len(verified["errors"]), 1, verified["errors"])
        error = verified["errors"][0]
        self.assertIn("Checksum mismatch", error)
        self.assertIn("scan.tiff", error)
        self.assertIn("expected", error)
        self.assertIn("got", error)

    def test_acceptance_open_archive_rejects_a_tampered_archive(self):
        self.save_sidecar()
        result = self.archive()
        self.assertTrue(result["ok"], result["message"])
        capture = self.out / "scan.tiff"
        data = bytearray(capture.read_bytes())
        data[len(data) // 2] ^= 0x01
        capture.write_bytes(bytes(data))
        with self.assertRaises(ValueError) as caught:
            open_archive(str(self.out))
        self.assertIn("Checksum mismatch", str(caught.exception))

    # -- acceptance: the archive is never written to (D9) ---------------

    def test_acceptance_open_and_render_leave_the_archive_untouched(self):
        self.save_sidecar()
        result = self.archive()
        self.assertTrue(result["ok"], result["message"])
        before = snapshot_tree(self.out)

        capture, recipe, _note = open_archive(str(self.out))
        self.render_outside(capture, recipe)

        self.assertEqual(snapshot_tree(self.out), before)
        self.assertFalse((self.out / "scan_edited.tiff").exists())

    def test_acceptance_archiving_never_writes_into_an_existing_archive(self):
        self.save_sidecar()
        first = self.archive()
        self.assertTrue(first["ok"], first["message"])
        before = snapshot_tree(self.out)

        second = self.archive()
        self.assertFalse(second["ok"])
        self.assertTrue(second["errors"])
        self.assertTrue(second["message"])
        self.assertEqual(snapshot_tree(self.out), before)
        verified = verify_archive(str(self.out))
        self.assertTrue(verified["ok"], verified["errors"])

    # -- acceptance: originals are never modified -----------------------

    def test_acceptance_original_source_stays_byte_identical(self):
        sidecar = self.save_sidecar()
        scan_before = self.scan.read_bytes()
        sidecar_before = sidecar.read_bytes()

        result = self.archive()
        self.assertTrue(result["ok"], result["message"])
        capture, recipe, _note = open_archive(str(self.out))
        self.render_outside(capture, recipe)

        self.assertEqual(self.scan.read_bytes(), scan_before)
        self.assertEqual(sidecar.read_bytes(), sidecar_before)

    def test_acceptance_archived_settings_keep_the_original_recipe_hash(self):
        self.save_sidecar()
        result = self.archive()
        self.assertTrue(result["ok"], result["message"])
        manifest = json.loads((self.out / MANIFEST_NAME).read_text())
        # The hidden coupling: the archived settings are a byte copy, so
        # the recipe's source path is never rewritten to the archive and
        # the recorded hash stays the original recipe hash.
        self.assertEqual(
            manifest["recipe"]["sha256"], recipes.recipe_hash(self.recipe)
        )
        archived = json.loads(
            (self.out / "scan.tiff.densilume.json").read_text()
        )
        self.assertEqual(archived["source"]["path"], str(self.scan))
        self.assertEqual(
            self.out.joinpath("scan.tiff.densilume.json").read_bytes(),
            self.tmp.joinpath("scan.tiff.densilume.json").read_bytes(),
        )

    # -- acceptance: failures are reported, never raised ----------------

    def test_acceptance_unwritable_output_returns_ok_false_not_an_exception(self):
        self.save_sidecar()
        blocker = self.tmp / "not-a-directory"
        blocker.write_text("x", encoding="utf-8")
        result = export_raw_archive(str(self.scan), str(blocker))
        self.assertFalse(result["ok"])
        self.assertTrue(result["errors"])
        self.assertTrue(result["message"])
        self.assertIsNone(result["manifest_path"])
        self.assertIsNone(result["render_fingerprint"])

        missing = export_raw_archive(str(self.tmp / "missing.tiff"), str(self.out))
        self.assertFalse(missing["ok"])
        self.assertTrue(missing["errors"])

        empty = export_raw_archive(str(self.scan), "")
        self.assertFalse(empty["ok"])
        self.assertTrue(empty["errors"])

    # -- acceptance: the open_archive contract for the UI block ---------

    def test_acceptance_open_archive_returns_capture_recipe_and_note(self):
        self.save_sidecar()
        result = self.archive()
        self.assertTrue(result["ok"], result["message"])
        capture, recipe, note = open_archive(str(self.out))
        self.assertEqual(Path(capture), self.out / "scan.tiff")
        self.assertIsInstance(recipe, recipes.Recipe)
        self.assertEqual(
            recipes.recipe_hash(recipe), recipes.recipe_hash(self.recipe)
        )
        self.assertEqual(note, OPENED_NOTE)
        # The folder and its manifest open the same archive.
        verified = verify_archive(str(self.out / MANIFEST_NAME))
        self.assertTrue(verified["ok"], verified["errors"])
        self.assertIsNotNone(verified["recipe"])

    def test_acceptance_archive_without_settings_still_opens(self):
        result = self.archive()
        self.assertTrue(result["ok"], result["message"])
        self.assertIsNone(result["recipe_path"])
        verified = verify_archive(str(self.out))
        self.assertTrue(verified["ok"], verified["errors"])
        self.assertIsNone(verified["recipe"])
        capture, recipe, note = open_archive(str(self.out))
        self.assertEqual(Path(capture), self.out / "scan.tiff")
        self.assertEqual(list(recipe.ops), [])
        self.assertEqual(note, NO_SETTINGS_NOTE)


class _StubEditPage:
    """The hooks ``attach_to_edit_page`` uses; no GTK."""

    def __init__(self):
        self.openers = []
        self.toasts = []

    def register_opener(self, opener, _patterns, _label):
        self.openers.append(opener)

    def get_working_space(self):
        return "srgb"

    def _toast(self, message):
        self.toasts.append(message)


class RenderReopenTests(unittest.TestCase):
    """Issue #194: a saved re-edit reopens from ``_renders/`` as itself.

    Headless: the Edit pane's archive opener and save hook run against a
    stub page, with the real ``render_file``. Run from the repo root:

        python3 -m unittest tests.test_raw_archive.RenderReopenTests -v
    """

    def setUp(self):
        self.tmp = make_scratch_dir()
        self.scan = self.tmp / "scan.tiff"
        Image.linear_gradient("L").resize((32, 32)).convert("RGB").save(self.scan)
        self.archive = self.tmp / "roll_01"
        result = export_raw_archive(str(self.scan), str(self.archive))
        self.assertTrue(result["ok"], result["message"])
        self.archive_bytes = snapshot_tree(self.archive)

    def tearDown(self):
        self.assertEqual(
            snapshot_tree(self.archive), self.archive_bytes, "the archive was written to"
        )
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_render_reopens_empty_and_its_sidecar_names_the_capture(self):
        """Saved render: empty recipe on reopen; sidecar source = the capture."""
        from studio import edit_io
        from studio.raw_archive import attach_to_edit_page

        page = _StubEditPage()
        attach_to_edit_page(page)
        target = page.openers[0](str(self.archive))
        capture = self.archive / "scan.tiff"
        self.assertEqual(target.image_path, str(capture))
        levels = {"op": "levels", "v": 1, "black": 40, "mid": 1.0, "white": 200}
        saved = edit_io.save_target(target, recipes.Recipe(ops=[levels]))
        self.assertTrue(saved["ok"], saved["message"])
        render = Path(saved["render"])
        self.assertEqual(render, self.tmp / "roll_01_renders" / "scan_edited.tiff")

        sidecar = recipes.load(saved["sidecar"])
        self.assertEqual(sidecar.source, recipes.source_from_file(str(capture)))
        self.assertEqual(sidecar.ops, [levels])

        reopened, note = edit_io.open_for_edit(render)
        self.assertIsNone(note)
        self.assertEqual(reopened.ops, [])
        self.assertEqual(Path(reopened.source["path"]), render)
        # The archive still verifies and opens as before.
        self.assertTrue(verify_archive(str(self.archive))["ok"])
        self.assertEqual(open_archive(str(self.archive))[0], str(capture))


class ScanOutputArchiveTests(unittest.TestCase):
    """Issue #195: a raw archive of a scan's output keeps the capture.

    A Preview-window scan passes on its ``<name>_adjusted.tiff`` (or,
    after a deep scan, the deep ``<name>.tiff``), not the capture. The
    raw archive must hold the capture those settings belong to, so the
    settings are applied once, never twice. Scan-shaped folders are
    built exactly as :func:`studio.jobs.write_adjusted_outputs` writes
    them; no scanner, no converter.

    Issue: https://github.com/NRC2021/densilume/issues/195

    Run from the repo root:

        python3 -m unittest tests.test_raw_archive.ScanOutputArchiveTests -v
    """

    EXPOSURE = {"levels": (10, 1.2, 240), "sharpen": 0.25}

    def setUp(self):
        self.tmp = make_scratch_dir()
        self.scans = self.tmp / "scans"
        self.scans.mkdir()
        self.out = self.tmp / "archive"

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def write_capture(self, name, shift=0):
        path = self.scans / name
        image = Image.new("RGB", (16, 12))
        for y in range(12):
            for x in range(16):
                image.putpixel((x, y), (x * 12 + shift, y * 16, (x + y) * 6))
        image.save(path, format="TIFF")
        return path

    def scan_with_settings(self, capture_name="scan.tiff"):
        """A capture, its sidecar and ``scan_adjusted.tiff``, as a scan writes them."""
        from studio.jobs import apply_exposure_adjustments, write_adjusted_outputs

        capture = self.write_capture(capture_name)
        adjusted = self.scans / "scan_adjusted.tiff"
        with Image.open(capture) as im:
            im.load()
            adjusted_image, steps = apply_exposure_adjustments(im, self.EXPOSURE)
        self.assertTrue(steps)
        sidecar, error = write_adjusted_outputs(
            self.EXPOSURE, str(capture), adjusted_image, str(adjusted), steps
        )
        self.assertIsNone(error)
        self.assertEqual(Path(sidecar), recipes.sidecar_path(capture))
        self.assertTrue(adjusted.is_file())
        return capture, adjusted

    def archived_names(self):
        return sorted(p.name for p in self.out.iterdir() if p.is_file())

    def test_adjusted_copy_archives_the_untouched_capture(self):
        """#195: archiving ``_adjusted`` holds the capture, byte-identical, and no ``_adjusted``."""
        capture, adjusted = self.scan_with_settings()
        before = snapshot_tree(self.scans)
        result = export_raw_archive(str(adjusted), str(self.out))
        self.assertTrue(result["ok"], result["message"])
        self.assertEqual(
            self.archived_names(),
            sorted(["scan.tiff", "scan.tiff.densilume.json", MANIFEST_NAME]),
        )
        self.assertEqual(Path(result["capture_path"]), self.out / "scan.tiff")
        self.assertEqual((self.out / "scan.tiff").read_bytes(), capture.read_bytes())
        manifest = json.loads((self.out / MANIFEST_NAME).read_text())
        self.assertEqual(
            set(manifest["checksums"]), {"scan.tiff", "scan.tiff.densilume.json"}
        )
        self.assertEqual(manifest["original_scan"]["archived_as"], "scan.tiff")
        self.assertEqual(snapshot_tree(self.scans), before)

    def test_opened_archive_renders_the_settings_once(self):
        """#195: the manifest fingerprint is ONE render of the capture, not a double render."""
        capture, adjusted = self.scan_with_settings()
        result = export_raw_archive(str(adjusted), str(self.out))
        self.assertTrue(result["ok"], result["message"])
        opened, recipe, note = open_archive(str(self.out))
        self.assertEqual(Path(opened), self.out / "scan.tiff")
        self.assertEqual(note, OPENED_NOTE)
        settings = recipes.load_sidecar(str(capture))["recipe"]
        self.assertEqual(recipes.recipe_hash(recipe), recipes.recipe_hash(settings))
        once = render_fingerprint(str(capture), settings)
        twice = render_fingerprint(str(adjusted), settings)
        self.assertNotEqual(once["sha256"], twice["sha256"])
        manifest = json.loads((self.out / MANIFEST_NAME).read_text())
        self.assertEqual(manifest["render_fingerprint"], once)
        self.assertEqual(result["render_fingerprint"], once)
        self.assertEqual(render_fingerprint(opened, recipe), once)

    def deep_output(self, adjusted, depth_id="16-gray"):
        """The deep ``scan.tiff`` a deep scan converts from ``adjusted``."""
        deep = self.scans / "scan.tiff"
        conversion = depth.convert_depth(str(adjusted), str(deep), depth_id)
        self.assertTrue(conversion["success"], conversion["error"])
        return deep

    def test_deep_output_archives_the_capture8_capture(self):
        """#195: archiving a deep ``<name>.tiff`` holds ``<name>_capture8.tiff``."""
        capture, adjusted = self.scan_with_settings("scan_capture8.tiff")
        # The deep output takes the final name: a different file entirely.
        deep = self.deep_output(adjusted)
        result = export_raw_archive(str(deep), str(self.out))
        self.assertTrue(result["ok"], result["message"])
        self.assertEqual(
            self.archived_names(),
            sorted(
                ["scan_capture8.tiff", "scan_capture8.tiff.densilume.json", MANIFEST_NAME]
            ),
        )
        self.assertEqual(
            (self.out / "scan_capture8.tiff").read_bytes(), capture.read_bytes()
        )
        settings = recipes.load_sidecar(str(capture))["recipe"]
        manifest = json.loads((self.out / MANIFEST_NAME).read_text())
        self.assertEqual(
            manifest["render_fingerprint"], render_fingerprint(str(capture), settings)
        )

    @unittest.skipUnless(
        depth.venv_available(), "48-bit output needs the filmscan venv"
    )
    def test_48_bit_deep_output_archives_the_capture8_capture(self):
        """#195: a 48-bit ``<name>.tiff`` (PIL mode ``RGB``) still counts as deep."""
        capture, adjusted = self.scan_with_settings("scan_capture8.tiff")
        deep = self.deep_output(adjusted, "48-rgb")
        with Image.open(deep) as im:
            self.assertEqual(im.mode, "RGB")  # the mode alone cannot tell
        result = export_raw_archive(str(deep), str(self.out))
        self.assertTrue(result["ok"], result["message"])
        self.assertEqual(Path(result["capture_path"]), self.out / "scan_capture8.tiff")
        self.assertEqual(
            (self.out / "scan_capture8.tiff").read_bytes(), capture.read_bytes()
        )

    def test_8_bit_rescan_archives_the_new_scan_not_an_old_capture8(self):
        """#195 review: an 8-bit rescan is archived, never an earlier deep scan's ``_capture8``.

        Luz's steps: a deep scan with Levels leaves ``scan_capture8.tiff``
        and its settings; an 8-bit rescan with the same name and no
        adjustments writes a new ``scan.tiff`` with no settings. The
        archive of ``scan.tiff`` must hold that new scan, with no
        settings: not the old capture, and not the old settings either.
        """
        _old_capture, adjusted = self.scan_with_settings("scan_capture8.tiff")
        self.deep_output(adjusted).unlink()  # the rescan replaces it
        rescan = self.write_capture("scan.tiff", shift=5)
        self.assertFalse(recipes.sidecar_path(rescan).exists())
        before = snapshot_tree(self.scans)
        result = export_raw_archive(str(rescan), str(self.out))
        self.assertTrue(result["ok"], result["message"])
        self.assertEqual(self.archived_names(), sorted(["scan.tiff", MANIFEST_NAME]))
        self.assertEqual(Path(result["capture_path"]), self.out / "scan.tiff")
        self.assertEqual((self.out / "scan.tiff").read_bytes(), rescan.read_bytes())
        self.assertIsNone(result["recipe_path"])
        manifest = json.loads((self.out / MANIFEST_NAME).read_text())
        self.assertIsNone(manifest["recipe"])
        self.assertEqual(set(manifest["checksums"]), {"scan.tiff"})
        self.assertEqual(
            manifest["render_fingerprint"],
            render_fingerprint(str(rescan), recipes.Recipe()),
        )
        self.assertEqual(snapshot_tree(self.scans), before)

    def test_adjusted_saved_in_edit_still_archives_the_capture(self):
        """#195 review: an ``_adjusted`` copy saved in Edit has settings, but the capture's win.

        Saving in the Edit pane gives ``scan_adjusted.tiff`` its own
        settings file (the capture's settings, already applied to it).
        The archive must still hold the untouched ``scan.tiff`` with its
        own settings, so they are applied once.
        """
        from studio.edit_io import open_for_edit, save_edit

        capture, adjusted = self.scan_with_settings()
        recipe, _note = open_for_edit(str(adjusted))
        saved = save_edit(str(adjusted), recipe)
        self.assertTrue(saved["ok"], saved["message"])
        self.assertEqual(Path(saved["sidecar"]), recipes.sidecar_path(adjusted))
        result = export_raw_archive(str(adjusted), str(self.out))
        self.assertTrue(result["ok"], result["message"])
        self.assertEqual(
            self.archived_names(),
            sorted(["scan.tiff", "scan.tiff.densilume.json", MANIFEST_NAME]),
        )
        self.assertEqual((self.out / "scan.tiff").read_bytes(), capture.read_bytes())
        self.assertEqual(
            (self.out / "scan.tiff.densilume.json").read_bytes(),
            recipes.sidecar_path(capture).read_bytes(),
        )
        settings = recipes.load_sidecar(str(capture))["recipe"]
        manifest = json.loads((self.out / MANIFEST_NAME).read_text())
        self.assertEqual(
            manifest["render_fingerprint"], render_fingerprint(str(capture), settings)
        )

    def test_plain_file_without_settings_is_archived_unchanged(self):
        """#195: no settings anywhere — the given file itself is archived (no regression)."""
        plain = self.write_capture("plain_adjusted.tiff")
        result = export_raw_archive(str(plain), str(self.out))
        self.assertTrue(result["ok"], result["message"])
        self.assertIsNone(result["recipe_path"])
        self.assertEqual(
            self.archived_names(), sorted(["plain_adjusted.tiff", MANIFEST_NAME])
        )
        self.assertEqual(
            (self.out / "plain_adjusted.tiff").read_bytes(), plain.read_bytes()
        )

    def test_missing_capture_is_refused_before_anything_is_written(self):
        """#195: settings whose capture is gone are never paired with the ``_adjusted`` copy."""
        capture, adjusted = self.scan_with_settings()
        capture.unlink()
        result = export_raw_archive(str(adjusted), str(self.out))
        self.assertFalse(result["ok"])
        self.assertIn("scan.tiff", result["message"])
        self.assertIn("missing", result["message"])
        self.assertFalse(self.out.exists())


def write_grey16(path, values, size) -> Path:
    """A 16-bit grey (``I;16``) TIFF holding ``values`` (0..65535)."""
    wide = Image.new("I", size)
    wide.putdata(list(values))
    wide.convert("I;16").save(path, format="TIFF")
    return Path(path)


def write_rgb48(path, values, size) -> Path:
    """A 48-bit RGB TIFF (16 bits per sample) holding ``values``.

    Pillow cannot write one, so this is a minimal uncompressed
    little-endian baseline TIFF. Pillow opens it as plain ``RGB``.
    """
    width, height = size
    data = b"".join(struct.pack("<3H", *rgb) for rgb in values)
    # (tag, type, count, value); type 3 = SHORT, 4 = LONG. None = offset.
    entries = [
        (256, 3, 1, width),
        (257, 3, 1, height),
        (258, 3, 3, None),  # BitsPerSample 16,16,16 (stored after the IFD)
        (259, 3, 1, 1),  # no compression
        (262, 3, 1, 2),  # RGB
        (273, 4, 1, None),  # StripOffsets
        (277, 3, 1, 3),  # SamplesPerPixel
        (278, 3, 1, height),  # RowsPerStrip
        (279, 4, 1, len(data)),  # StripByteCounts
        (284, 3, 1, 1),  # chunky
    ]
    bits_offset = 8 + 2 + 12 * len(entries) + 4
    data_offset = bits_offset + 6
    out = [b"II*\x00", struct.pack("<I", 8), struct.pack("<H", len(entries))]
    for tag, kind, count, value in entries:
        if tag == 258:
            value = bits_offset
        elif tag == 273:
            value = data_offset
        if kind == 3 and count == 1:
            out.append(struct.pack("<HHIHH", tag, kind, count, value, 0))
        else:
            out.append(struct.pack("<HHII", tag, kind, count, value))
    out.append(struct.pack("<I", 0))
    out.append(struct.pack("<3H", 16, 16, 16))
    out.append(data)
    Path(path).write_bytes(b"".join(out))
    return Path(path)


def pixel_fingerprint(image) -> str:
    """Decision D8's framing: SHA-256 of ``<mode>:<w>x<h>:`` + raw bytes."""
    framed = f"{image.mode}:{image.width}x{image.height}:".encode("ascii")
    return hashlib.sha256(framed + image.tobytes()).hexdigest()


class SixteenBitGreyFingerprintTests(unittest.TestCase):
    """Issue #289: a 16-bit grey archive records its real picture's fingerprint.

    The fingerprint used to convert a 16-bit grey (``I;16``) capture
    with Pillow's ``convert("RGB")``, which clips every value above 255
    to white, so two different pictures of one size got one
    fingerprint. It now narrows them like :func:`studio.render.render_file`
    does (``studio.depth.narrow_to_8bit``), and the manifest records the
    fingerprint version. Every other input keeps today's values, pinned
    below. No scanner, no converter, no venv.

    Issue: https://github.com/NRC2021/densilume/issues/289

    Run from the repo root:

        python3 -m unittest tests.test_raw_archive.SixteenBitGreyFingerprintTests -v
    """

    SIZE = (16, 12)

    #: Today's fingerprints (origin/main b8b537c, before #289) for every
    #: input that is not 16-bit grey: ``{input: {recipe: (mode, sha256)}}``,
    #: with no settings ("none") and with :meth:`levels_recipe`
    #: ("levels"). #289 must leave every one unchanged. Levels drops
    #: RGBA's alpha (the render is RGB), so only "none" keeps it.
    PINNED = {
        "L": {
            "none": ("L", "4ea419ac9ad888b562bea89bec7350b20c8cb351699c34da06fc210bb1182dda"),
            "levels": ("L", "8ee9f1c58bd56783981d1b3d120808833ba510b484c61362c299ec82e84eaac8"),
        },
        "RGB": {
            "none": ("RGB", "0825f0ac6c3ecd51f8cbd3273953817be316c8c7f37e752425d2f591574602a6"),
            "levels": ("RGB", "f644e404de171c656a7316c4d36da7649cc2dc0435c93a58d4c94579e83c5ef9"),
        },
        "RGBA": {
            "none": ("RGBA", "88587f4934f304dcbc9ad5f2dde5e57553099f623674be8014ab41a8706c1264"),
            "levels": ("RGB", "f644e404de171c656a7316c4d36da7649cc2dc0435c93a58d4c94579e83c5ef9"),
        },
        "RGB48": {
            "none": ("RGB", "0825f0ac6c3ecd51f8cbd3273953817be316c8c7f37e752425d2f591574602a6"),
            "levels": ("RGB", "f644e404de171c656a7316c4d36da7649cc2dc0435c93a58d4c94579e83c5ef9"),
        },
    }

    def setUp(self):
        self.tmp = make_scratch_dir()
        self.scans = self.tmp / "scans"
        self.scans.mkdir()
        self.out = self.tmp / "archive"

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def grey8(self, name, shift=0):
        """An 8-bit grey picture with no black pixel (tones 1..255)."""
        width, height = self.SIZE
        image = Image.new("L", self.SIZE)
        image.putdata(
            [1 + (x * 13 + y * 7 + shift) % 255 for y in range(height) for x in range(width)]
        )
        path = self.scans / name
        image.save(path, format="TIFF")
        return path

    def upconverted(self, source, name):
        """The app's own "16-gray" upconversion of ``source``."""
        target = self.scans / name
        result = depth.convert_depth(str(source), str(target), "16-gray")
        self.assertTrue(result["success"], result["error"])
        with Image.open(target) as check:
            self.assertTrue(check.mode.startswith("I;16"), check.mode)
        return target

    def levels_recipe(self, path):
        return recipes.exposure_to_recipe(
            {"levels": (10, 1.2, 240)}, source=recipes.source_from_file(path)
        )

    # -- the issue's test ----------------------------------------------

    def test_two_16_bit_grey_pictures_get_different_fingerprints(self):
        """#289: two different 16-bit grey pictures of one size never share a fingerprint."""
        first = self.upconverted(self.grey8("a.tiff"), "a16.tiff")
        second = self.upconverted(self.grey8("b.tiff", shift=40), "b16.tiff")
        recipe = recipes.Recipe()
        self.assertNotEqual(
            render_fingerprint(first, recipe)["sha256"],
            render_fingerprint(second, recipe)["sha256"],
        )

    def test_16_bit_grey_fingerprint_is_the_render_file_picture(self):
        """#289: the fingerprint is of the very pixels ``render_file`` writes for 16-bit grey."""
        source16 = self.upconverted(self.grey8("grey.tiff"), "grey16.tiff")
        before = source16.read_bytes()
        recipe = self.levels_recipe(source16)
        rendered_path = self.tmp / "rendered.tiff"
        result = render_file(str(source16), recipe, str(rendered_path))
        self.assertTrue(result["success"], result["error"])
        fingerprint = render_fingerprint(source16, recipe)
        with Image.open(rendered_path) as rendered:
            rendered.load()
            self.assertEqual(fingerprint["mode"], rendered.mode)
            self.assertEqual(fingerprint["size"], list(rendered.size))
            self.assertEqual(fingerprint["sha256"], pixel_fingerprint(rendered))
        self.assertEqual(fingerprint["steps"], result["steps"])
        self.assertEqual(source16.read_bytes(), before, "16-bit source was modified")

    def test_16_bit_grey_fingerprint_equals_its_8_bit_source(self):
        """#289: an upconverted grey file fingerprints exactly like the 8-bit file it came from."""
        source8 = self.grey8("grey.tiff")
        source16 = self.upconverted(source8, "grey16.tiff")
        recipe = self.levels_recipe(source8)
        self.assertEqual(
            render_fingerprint(source16, recipe), render_fingerprint(source8, recipe)
        )

    # -- everything else keeps today's fingerprint --------------------

    def pinned_inputs(self):
        """``{name: path}`` for every pinned input, built from formulas."""
        width, height = self.SIZE
        coords = [(x, y) for y in range(height) for x in range(width)]
        rgb = [(x * 12 + 1, y * 16 + 3, (x + y) * 6 + 5) for x, y in coords]
        paths = {}
        grey = Image.new("L", self.SIZE)
        grey.putdata([(x * 13 + y * 7) % 256 for x, y in coords])
        paths["L"] = self.scans / "grey8.tiff"
        grey.save(paths["L"], format="TIFF")
        colour = Image.new("RGB", self.SIZE)
        colour.putdata(rgb)
        paths["RGB"] = self.scans / "rgb.tiff"
        colour.save(paths["RGB"], format="TIFF")
        alpha = Image.new("RGBA", self.SIZE)
        alpha.putdata([value + ((x * 16 + y) % 256,) for value, (x, y) in zip(rgb, coords)])
        paths["RGBA"] = self.scans / "rgba.tiff"
        alpha.save(paths["RGBA"], format="TIFF")
        # Multiples of 257, so every way of reading 16 bits as 8 agrees.
        paths["RGB48"] = write_rgb48(
            self.scans / "rgb48.tiff",
            [tuple(v * 257 for v in value) for value in rgb],
            self.SIZE,
        )
        return paths

    def test_other_inputs_keep_todays_fingerprints(self):
        """#289: 8-bit grey, RGB, RGBA and 48-bit RGB fingerprints are unchanged (pinned)."""
        paths = self.pinned_inputs()
        self.assertEqual(set(paths), set(self.PINNED))
        for name, path in paths.items():
            for label, recipe, steps in (
                ("none", recipes.Recipe(), []),
                ("levels", self.levels_recipe(path), ["levels"]),
            ):
                with self.subTest(input=name, recipe=label):
                    fingerprint = render_fingerprint(path, recipe)
                    self.assertEqual(
                        (fingerprint["mode"], fingerprint["sha256"]),
                        self.PINNED[name][label],
                    )
                    self.assertEqual(fingerprint["size"], list(self.SIZE))
                    self.assertEqual(fingerprint["steps"], steps)

    def test_48_bit_rgb_reads_as_rgb_like_render_file(self):
        """#289 scope check: 48-bit RGB opens as 8-bit ``RGB``, unclipped, in both paths."""
        path = self.pinned_inputs()["RGB48"]
        recipe = self.levels_recipe(path)
        rendered_path = self.tmp / "rendered48.tiff"
        result = render_file(str(path), recipe, str(rendered_path))
        self.assertTrue(result["success"], result["error"])
        with Image.open(rendered_path) as rendered:
            rendered.load()
            self.assertEqual(
                render_fingerprint(path, recipe)["sha256"], pixel_fingerprint(rendered)
            )

    # -- the manifest's fingerprint version ----------------------------

    def deep_grey_scan(self):
        """A deep "16-gray" ``scan.tiff`` with its own settings and no ``_capture8``.

        A deep scan with no adjustments archives the upconverted file
        itself (#195), so this is how a 16-bit grey capture reaches the
        fingerprint.
        """
        source8 = self.grey8("scan8.tiff")
        deep = self.upconverted(source8, "scan.tiff")
        source8.unlink()
        recipes.save_sidecar(self.levels_recipe(deep), deep)
        return deep

    def test_new_archive_records_the_fingerprint_version(self):
        """#289: a new archive's manifest says which fingerprint version it holds."""
        deep = self.deep_grey_scan()
        before = snapshot_tree(self.scans)
        result = export_raw_archive(str(deep), str(self.out))
        self.assertTrue(result["ok"], result["message"])
        self.assertEqual(Path(result["capture_path"]), self.out / "scan.tiff")
        manifest = json.loads((self.out / MANIFEST_NAME).read_text())
        self.assertEqual(manifest[FINGERPRINT_VERSION_KEY], FINGERPRINT_VERSION)
        self.assertEqual(fingerprint_version(manifest), FINGERPRINT_VERSION)
        self.assertEqual(FINGERPRINT_VERSION, 2)
        settings = recipes.load_sidecar(str(deep))["recipe"]
        self.assertEqual(manifest["render_fingerprint"], render_fingerprint(deep, settings))
        self.assertEqual(manifest["render_fingerprint"]["mode"], "L")
        self.assertTrue(verify_archive(str(self.out))["ok"])
        self.assertEqual(snapshot_tree(self.scans), before)

    def test_old_format_archive_still_verifies_and_reads_as_version_1(self):
        """#289: an archive written before the version key still verifies and opens."""
        deep = self.deep_grey_scan()
        result = export_raw_archive(str(deep), str(self.out))
        self.assertTrue(result["ok"], result["message"])
        # Rewrite the manifest exactly as the old code wrote it: no
        # version key, and the old fingerprint (clipped to white).
        manifest_path = self.out / MANIFEST_NAME
        manifest = json.loads(manifest_path.read_text())
        del manifest[FINGERPRINT_VERSION_KEY]
        settings = recipes.load_sidecar(str(deep))["recipe"]
        with Image.open(deep) as image:
            image.load()
            old, steps = render(image.convert("RGB"), settings)
        manifest["render_fingerprint"] = {
            "sha256": pixel_fingerprint(old),
            "mode": old.mode,
            "size": list(old.size),
            "steps": list(steps),
        }
        self.assertNotEqual(
            manifest["render_fingerprint"]["sha256"], result["render_fingerprint"]["sha256"]
        )
        manifest_path.write_text(json.dumps(manifest, indent=2) + "\n")

        self.assertEqual(fingerprint_version(manifest), 1)
        verified = verify_archive(str(self.out))
        self.assertTrue(verified["ok"], verified["errors"])
        self.assertEqual(fingerprint_version(verified["manifest"]), 1)
        capture, recipe, note = open_archive(str(self.out))
        self.assertEqual(Path(capture), self.out / "scan.tiff")
        self.assertEqual(note, OPENED_NOTE)

    def test_fingerprint_version_reads_only_a_usable_value(self):
        """#289: a missing key is version 1; a manifest or value that is not usable is None."""
        self.assertEqual(fingerprint_version({}), 1)
        self.assertEqual(fingerprint_version({FINGERPRINT_VERSION_KEY: 2}), 2)
        self.assertEqual(fingerprint_version({FINGERPRINT_VERSION_KEY: 3}), 3)
        for bad in (None, 0, -1, True, "2", 2.0, [2]):
            with self.subTest(value=bad):
                self.assertIsNone(fingerprint_version({FINGERPRINT_VERSION_KEY: bad}))
        for manifest in (None, [], "manifest"):
            with self.subTest(manifest=manifest):
                self.assertIsNone(fingerprint_version(manifest))


if __name__ == "__main__":
    unittest.main()
