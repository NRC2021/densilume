"""Issue #141 — the preview window's exposure-settings seam tolerates ops
outside the original six.

``studio/ui/preview_window.py`` writes the Adjustments panel's recipe back
into the selected exposure through ``recipe.exposure_settings_from_recipe()``
(``_on_adjustments_changed``) and reads a saved sidecar through
``recipe.recipe_to_exposure()`` (``apply_saved_settings``). Both helpers raise
``ValueError`` for any op outside ``defect_repair``, ``neutral``, ``film_look``,
``levels``, ``grain`` and ``sharpen``, so a panel that carries a non-legacy op
used to blow up on every slider move and a valid sidecar holding one was
reported as unreadable. The window now drops non-legacy ops at that seam only:
the live preview still renders the whole recipe, and the exposure's six keys
keep the legacy six. Since issue #158 the ops that seam drops are kept in the
exposure's ``extra_ops`` and scans apply them, so no toast says a tool is "not
applied to scans" any more; ``tests/test_scan_full_recipe.py`` covers that.

Most tests use ``retouch`` — a registered op outside the six (issue #96) that
reaches the same seam and fails the same way — so they do not depend on any
one round-2 op. ``curves`` (issue #78) is the first round-2 op with a panel
card, and ``test_a_real_curve_edit_keeps_the_other_cards_working`` drives
that card in the Preview window itself. ``test_sidecar_with_round_2_ops_loads``
checks the sidecar-load criterion on real round-2 ops: a curve (#78) and
per-channel levels (#77).

Layers, all with the scanner stubbed (a hard project constraint — no test may
ever touch the real V550):

1. ``LegacyOpSetTests`` — the seam's op set is exactly what
   ``recipe.exposure_to_recipe`` writes, and the filter keeps canonical order.

2. ``AdjustmentSeamTests`` — a recipe with a non-legacy op no longer raises on
   the adjustment path (directly and through a real slider move), the exposure
   dict gains no new key (the op goes into its ``extra_ops``, issue #158), the
   live preview is still requested with the whole recipe, and a legacy-only
   recipe produces exactly the dict the unfiltered helper produces.

Per-channel levels (issue #77) are handled like a non-legacy op: the
exposure's ``levels`` key keeps the master black/mid/white and the R/G/B
values go into ``extra_ops`` (issue #158). Save Settings to Capture keeps
from the existing sidecar only the ops the panel has no tool for (retouch
strokes), so it no longer brings back saved R/G/B overrides or a curve the
window reset (issue #158; ``PerChannelLevelsSeamTests``,
``PerChannelLevelsWindowTests``).
``ClippingOverlayWindowTests`` covers the window's use of the Levels card's
``Show clipping`` toggle.

3. ``SidecarSeamTests`` — a sidecar holding a non-legacy op loads (the capture's
   bytes are unchanged); retouch strokes, which never travel to another image
   (decision D4), are left out and the toast names them
   (``SETTINGS_LOADED_PARTIAL``), while a curve and per-channel levels load
   into the exposure (issue #158). A legacy-only sidecar keeps the exact
   ``Settings loaded from <name>`` toast, and a corrupt sidecar and a film look
   at a strength the exposure dict cannot express still fall back to defaults.

Issue: https://github.com/NRC2021/densilume/issues/141

Run from the repo root:

    python3 -m unittest tests.test_preview_seam -v
"""

import hashlib
import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from PIL import Image

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tests import gui_harness  # noqa: E402

# The recipe API and the film profiles are pure: importable headless.
from studio import filmprofiles  # noqa: E402
from studio import recipe as recipe_module  # noqa: E402

_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None

HEALTHY_SCANNER = SimpleNamespace(
    device_name="epkowa:interpreter:001:041",
    model="Epson Perfection V550 Photo",
)

#: A registered op outside the legacy six (issue #96): one heal stroke.
RETOUCH_OP = {
    "op": "retouch",
    "v": 1,
    "strokes": [
        {"mode": "heal", "points": [[0.5, 0.5]], "radius": 0.02, "hardness": 0.5}
    ],
}

LEVELS_OP = {"op": "levels", "v": 1, "black": 10, "mid": 1.4, "white": 240}


def make_scratch_dir() -> Path:
    """A private throwaway directory for one test."""
    return Path(
        tempfile.mkdtemp(prefix="pn-preview-seam-tests-", dir=_SCRATCH_BASE)
    ).resolve()


def wait_until(predicate, timeout=10.0):
    """Pump the main loop (non-blocking) until predicate() is true."""
    import gi

    gi.require_version("GLib", "2.0")
    from gi.repository import GLib

    context = GLib.MainContext.default()
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() > deadline:
            return False
        if not context.iteration(False):
            time.sleep(0.001)
    return True


def stub_scanner_probes(test_case):
    """House rule: every test that pumps the main loop stubs the probe.

    Pumping dispatches leftover idle device probes from OTHER tests'
    ScanPages — they must hit a stub here, never the real `scanimage -L`.
    """
    for name, stub in (
        ("list_scanners", lambda timeout=30: [HEALTHY_SCANNER]),
    ):
        probe = mock.patch.object(scan_module, name, stub)
        probe.start()
        test_case.addCleanup(probe.stop)


def _gtk_available() -> bool:
    try:
        import gi

        gi.require_version("Gtk", "4.0")
        gi.require_version("Adw", "1")
        gi.require_version("Gdk", "4.0")
        gi.require_version("Graphene", "1.0")
        return True
    except Exception:
        return False


GTK_AVAILABLE = _gtk_available()


if GTK_AVAILABLE:
    import studio.ui.preview_window as preview_window_module
    import studio.ui.scan_page as scan_module
    from studio.settings import Settings
    from studio.ui.preview_window import PreviewWindow

    #: What a window that showed a curve and the R/G/B levels has
    #: recorded in ``exposure["shown_ops"]`` (#245 assumption 5).
    SHOWN_ALL = frozenset({"curves", "r", "g", "b"})

    #: A window that never showed a curve or per-channel levels.
    SHOWN_NOTHING = frozenset()


def write_capture(path) -> Path:
    """A tiny real TIFF standing in for a capture (never opened for writing)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (40, 30), (100, 120, 140)).save(path, format="TIFF")
    return path


def build_preview(path) -> Path:
    """A deterministic synthetic preview scan for ``show_preview``."""
    path = Path(path)
    im = Image.new("RGB", (200, 100), (128, 128, 128))
    for start, colour in ((20, (40, 70, 90)), (110, (150, 120, 80))):
        im.paste(Image.new("RGB", (60, 100), colour), (start, 0))
    im.save(path, format="TIFF")
    return path


class _DisplayTestCase(unittest.TestCase):
    """Shared display canary for widget-building test classes."""

    @classmethod
    def setUpClass(cls):
        try:
            import gi

            gi.require_version("Gtk", "4.0")
            gi.require_version("Adw", "1")
            from gi.repository import Gtk
        except Exception as exc:  # pragma: no cover - env dependent
            raise unittest.SkipTest(f"GTK/libadwaita unavailable: {exc}")
        if not Gtk.init_check():
            raise unittest.SkipTest("no display available for GUI wiring tests")
        try:
            Gtk.Window()
        except RuntimeError as exc:
            raise unittest.SkipTest(f"no usable display for GUI wiring tests: {exc}")
        cls.Gtk = Gtk


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class LegacyOpSetTests(unittest.TestCase):
    """The seam drops exactly the ops an exposure dict cannot express."""

    def test_op_set_matches_what_exposure_to_recipe_writes(self):
        """Drift guard: a new op in exposure_to_recipe must join the set."""
        written = recipe_module.exposure_to_recipe(
            {
                "heal": True,
                "heal_sensitivity": 70,
                "wb_gains": (1.15, 0.95, 0.9),
                "profile": filmprofiles.PROFILES[0]["id"],
                "levels": (10, 1.4, 240),
                "grain": 4,
                "sharpen": 2.0,
            }
        )
        self.assertEqual(
            {op["op"] for op in written.ops},
            set(preview_window_module.LEGACY_EXPOSURE_OPS),
        )

    def test_filter_keeps_only_legacy_ops_in_canonical_order(self):
        full = recipe_module.Recipe(
            ops=[RETOUCH_OP, LEVELS_OP, {"op": "sharpen", "v": 1, "amount": 2.0}]
        )
        kept = preview_window_module._legacy_exposure_recipe(full)
        self.assertEqual([op["op"] for op in kept.ops], ["levels", "sharpen"])
        # The source recipe is never mutated (deep copies all the way down).
        self.assertEqual([op["op"] for op in full.ops], ["retouch", "levels", "sharpen"])

    def test_filter_of_a_legacy_only_recipe_is_the_same_recipe(self):
        legacy = recipe_module.Recipe(ops=[LEVELS_OP])
        self.assertEqual(
            preview_window_module._legacy_exposure_recipe(legacy).to_dict(),
            legacy.to_dict(),
        )

    def test_dropped_tool_labels_name_each_left_out_tool_once(self):
        full = recipe_module.Recipe(ops=[RETOUCH_OP, LEVELS_OP])
        self.assertEqual(
            preview_window_module._dropped_tool_labels(full), ["retouch"]
        )
        self.assertEqual(
            preview_window_module._dropped_tool_labels(
                recipe_module.Recipe(ops=[LEVELS_OP])
            ),
            [],
        )

    def test_with_kept_ops_merges_only_non_legacy_ops_in_canonical_order(self):
        new = recipe_module.Recipe(
            ops=[{"op": "sharpen", "v": 1, "amount": 2.0}],
            source={"path": "x.tiff", "sha256": "0" * 64, "size": [1, 1], "kind": "unknown"},
        )
        existing = recipe_module.Recipe(ops=[RETOUCH_OP, LEVELS_OP])

        merged = preview_window_module._with_kept_ops(new, existing, SHOWN_ALL)

        # retouch comes over; the existing levels does NOT override the
        # exposure (which has none) — legacy ops come from the new recipe.
        self.assertEqual([op["op"] for op in merged.ops], ["retouch", "sharpen"])
        self.assertEqual(merged.ops[0], existing.ops[0])
        self.assertEqual(merged.source, new.source)
        # Neither input is mutated.
        self.assertEqual([op["op"] for op in new.ops], ["sharpen"])
        self.assertEqual([op["op"] for op in existing.ops], ["retouch", "levels"])

    def test_with_kept_ops_of_a_legacy_only_sidecar_is_the_new_recipe(self):
        new = recipe_module.Recipe(ops=[{"op": "sharpen", "v": 1, "amount": 2.0}])
        existing = recipe_module.Recipe(ops=[LEVELS_OP])
        self.assertEqual(
            preview_window_module._with_kept_ops(
                new, existing, SHOWN_ALL
            ).to_dict(),
            new.to_dict(),
        )

    def test_with_kept_ops_never_brings_back_a_tool_the_window_showed(self):
        """Issue #158: a curve or R/G/B levels the window showed and that
        are missing from it were removed there on purpose, so the old
        file's are dropped; retouch strokes (never shown) are still kept."""
        new = recipe_module.Recipe(ops=[{"op": "sharpen", "v": 1, "amount": 2.0}])
        existing = recipe_module.Recipe(
            ops=[
                RETOUCH_OP,
                dict(LEVELS_OP, r=[40, 1.0, 200]),
                {"op": "curves", "v": 1, "master": [[0, 0], [128, 100], [255, 255]]},
            ]
        )
        merged = preview_window_module._with_kept_ops(new, existing, SHOWN_ALL)
        self.assertEqual([op["op"] for op in merged.ops], ["retouch", "sharpen"])
        self.assertEqual(
            preview_window_module._kept_labels(new, existing, SHOWN_ALL),
            ["retouch"],
        )

    def test_with_kept_ops_keeps_a_tool_the_window_never_showed(self):
        """#245 assumption 5 (River, 2026-12-21): an Edit-pane curve and
        R/G/B levels the window never showed are kept, never deleted."""
        new = recipe_module.Recipe(ops=[{"op": "sharpen", "v": 1, "amount": 2.0}])
        curve = {"op": "curves", "v": 1, "master": [[0, 0], [128, 100], [255, 255]]}
        existing = recipe_module.Recipe(
            ops=[RETOUCH_OP, dict(LEVELS_OP, r=[40, 1.0, 200]), curve]
        )
        merged = preview_window_module._with_kept_ops(new, existing, SHOWN_NOTHING)
        by_id = {op["op"]: op for op in merged.ops}
        self.assertEqual(sorted(by_id), ["curves", "levels", "retouch", "sharpen"])
        self.assertEqual(by_id["curves"]["master"], curve["master"])
        self.assertEqual(by_id["levels"]["r"], [40, 1.0, 200])
        self.assertEqual(
            sorted(preview_window_module._kept_labels(new, existing, SHOWN_NOTHING)),
            sorted(["retouch", "curves", preview_window_module.PER_CHANNEL_LEVELS_LABEL]),
        )

    def test_shown_keys_name_other_tools_and_channel_overrides(self):
        rec = recipe_module.Recipe(
            ops=[
                dict(LEVELS_OP, g=[10, 1.0, 240]),
                {"op": "curves", "v": 1, "master": [[0, 0], [255, 255]]},
                {"op": "sharpen", "v": 1, "amount": 1.0},
            ]
        )
        self.assertEqual(
            preview_window_module._shown_keys(rec), {"curves", "g"}
        )


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class AdjustmentSeamTests(_DisplayTestCase):
    """The panel -> exposure dict write-back (issue #141)."""

    def setUp(self):
        self.tmp = make_scratch_dir()
        self._windows = []
        stub_scanner_probes(self)  # these tests may pump the main loop
        self.threads_before = gui_harness.running_threads()

    def tearDown(self):
        # A live render still running or not yet shown lands here, never
        # in a later test (#403).
        gui_harness.finish_work(self, self.threads_before)
        for window in self._windows:
            window._live.cancel()  # never let a timer outlive the test
            window.destroy()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def make_window(self):
        window = PreviewWindow(settings=Settings(path=self.tmp / "settings.json"))
        self._windows.append(window)
        window._canvas.set_preview(None, (600, 300), (200.0, 300.0))
        index = window._canvas.add_exposure_px((0, 0, 100, 100))
        window._canvas.set_selected(index)
        return window

    def test_non_legacy_op_does_not_raise_on_the_adjustment_path(self):
        window = self.make_window()
        exposure = window._canvas.exposures[0]
        window._adjust_panel.set_recipe(
            recipe_module.Recipe(ops=[RETOUCH_OP, LEVELS_OP])
        )
        keys_before = set(exposure)

        # The seam itself: no ValueError for the op it cannot express.
        window._on_adjustments_changed(window._adjust_panel)
        self.assertEqual(exposure["levels"], (10, 1.4, 240))

        # And the real user path: a slider move reaches the same seam.
        with mock.patch.object(window, "_request_live_preview") as request:
            window._adjust_panel.tools["sharpen"].row.set_value(2.5)
        self.assertEqual(exposure["sharpen"], 2.5)
        self.assertEqual(exposure["levels"], (10, 1.4, 240))
        request.assert_called_once_with()

        # No new key: the op the six keys cannot express is kept in the
        # exposure's extra_ops (issue #158), and the panel still holds it.
        # The new sharpening starts brightness-only, and that mode is
        # kept there too (#98, River's option A).
        self.assertEqual(set(exposure), keys_before)
        self.assertEqual(
            [op["op"] for op in exposure["extra_ops"]], ["retouch", "sharpen"]
        )
        self.assertIn("retouch", [op["op"] for op in window._adjust_panel.get_recipe().ops])

    def test_pasted_partial_film_look_lands_at_full_strength(self):
        """#202: the Preview window still shows a pasted look at full strength.

        The Film look tool now keeps a partial strength, but an exposure
        can only hold a look at 1.0: a paste must not fail, and a later
        slider move must not raise on the exposure write-back.
        """
        window = self.make_window()
        exposure = window._canvas.exposures[0]
        profile = filmprofiles.PROFILES[0]["id"]
        pasted = recipe_module.Recipe(
            ops=[{"op": "film_look", "v": 1, "profile": profile, "strength": 0.5}]
        )
        with mock.patch.object(window, "_request_live_preview"):
            window._on_toolbar_set_recipe(pasted)
            self.assertEqual(exposure["profile"], profile)
            window._adjust_panel.tools["sharpen"].row.set_value(2.5)
        self.assertEqual(exposure["sharpen"], 2.5)
        self.assertIn(
            {"op": "film_look", "v": 1, "profile": profile, "strength": 1.0},
            window._adjust_panel.get_recipe().ops,
        )
        self.assertEqual(pasted.ops[0]["strength"], 0.5)  # input untouched

    def test_a_real_curve_edit_keeps_the_other_cards_working(self):
        """Issue #78 on top of #141: the Curves card in the Preview window.

        A curve is a non-legacy op: drawing one must not raise, it must
        reach the live preview, it must go into the exposure's
        ``extra_ops`` (issue #158) rather than a key of its own, and the
        other cards must keep writing to the exposure.
        """
        window = self.make_window()
        exposure = window._canvas.exposures[0]
        keys_before = set(exposure)
        curves_tool = window._adjust_panel.tools["curves"]

        with mock.patch.object(window, "_request_live_preview") as request:
            # "Light S" is dropdown entry 2 (0 is the Preset… placeholder).
            curves_tool.preset_dropdown.set_selected(2)
            window._adjust_panel.tools["sharpen"].row.set_value(2.5)
        self.assertEqual(request.call_count, 2)

        self.assertEqual(exposure["sharpen"], 2.5)
        self.assertEqual(set(exposure), keys_before)
        # The brightness-only start of the new sharpening travels too
        # (#98, River's option A).
        self.assertEqual(
            [op["op"] for op in exposure["extra_ops"]], ["curves", "sharpen"]
        )
        panel_ops = [op["op"] for op in window._adjust_panel.get_recipe().ops]
        self.assertIn("curves", panel_ops)
        self.assertIn("sharpen", panel_ops)

    def test_legacy_only_recipe_behaves_exactly_as_before(self):
        window = self.make_window()
        exposure = window._canvas.exposures[0]
        window._adjust_panel.set_recipe(
            recipe_module.exposure_to_recipe(
                {
                    "heal": True,
                    "heal_sensitivity": 70,
                    "wb_gains": (1.15, 0.95, 0.9),
                    "profile": filmprofiles.PROFILES[0]["id"],
                    "levels": (10, 1.4, 240),
                    "grain": 4,
                    "sharpen": 2.0,
                }
            )
        )
        with mock.patch.object(window, "_request_live_preview") as request:
            window._adjust_panel.tools["sharpen"].row.set_value(3.0)

        expected = recipe_module.exposure_settings_from_recipe(
            window._adjust_panel.get_recipe()
        )
        for key, value in expected.items():
            with self.subTest(key=key):
                self.assertEqual(exposure[key], value)
        self.assertEqual(exposure["sharpen"], 3.0)
        request.assert_called_once_with()

    def test_live_preview_still_renders_the_whole_recipe(self):
        """The renderer keeps getting the full recipe, non-legacy op included."""
        render_calls = []

        def fake_render(image, recipe_obj):
            ops = [op["op"] for op in recipe_obj.to_dict()["ops"]]
            render_calls.append((image.size, ops))
            return Image.new("RGB", image.size, (10, 20, 30))

        window = PreviewWindow(settings=Settings(path=self.tmp / "settings.json"))
        self._windows.append(window)
        preview = build_preview(self.tmp / "preview.tiff")
        with Image.open(preview) as im:
            width, height = im.size
        window.show_preview(
            {
                "output_path": str(preview),
                "width": width,
                "height": height,
                "dpi": (200.0, 200.0),
                "requested_mm": (0.0, 0.0, 215.9, 297.18),
            }
        )
        if not window._canvas.exposures:
            window._on_add_exposure(None)
        window._canvas.set_selected(0)
        window._adjust_panel.set_recipe(
            recipe_module.Recipe(ops=[RETOUCH_OP, LEVELS_OP])
        )

        with mock.patch("studio.render.render_proxy", side_effect=fake_render), (
            mock.patch.object(
                preview_window_module,
                "pil_to_texture",
                lambda im: ("tex", im.getpixel((0, 0))),
            )
        ):
            window._adjust_panel.tools["sharpen"].row.set_value(2.5)
            # Only a render of this window's own picture counts: work an
            # earlier test left behind may render another one (#403).
            def own_renders():
                return [ops for size, ops in render_calls if size == (width, height)]

            self.assertTrue(
                wait_until(own_renders, timeout=10.0),
                f"the live preview never rendered the picture: {render_calls}",
            )
        self.assertEqual(own_renders()[-1], ["retouch", "levels", "sharpen"])
        self.assertEqual(window._canvas.exposures[0]["sharpen"], 2.5)

    def test_preview_tiff_is_never_modified(self):
        window = PreviewWindow(settings=Settings(path=self.tmp / "settings.json"))
        self._windows.append(window)
        preview = build_preview(self.tmp / "preview.tiff")
        before = hashlib.sha256(preview.read_bytes()).hexdigest()
        with Image.open(preview) as im:
            width, height = im.size
        window.show_preview(
            {
                "output_path": str(preview),
                "width": width,
                "height": height,
                "dpi": (200.0, 200.0),
                "requested_mm": (0.0, 0.0, 215.9, 297.18),
            }
        )
        if not window._canvas.exposures:
            window._on_add_exposure(None)
        window._canvas.set_selected(0)
        window._adjust_panel.set_recipe(
            recipe_module.Recipe(ops=[RETOUCH_OP, LEVELS_OP])
        )
        window._on_adjustments_changed(window._adjust_panel)
        self.assertEqual(hashlib.sha256(preview.read_bytes()).hexdigest(), before)


class _SidecarWindowCase(_DisplayTestCase):
    """A window with one selected exposure, in a scratch dir (no tests)."""

    def setUp(self):
        self.tmp = make_scratch_dir()
        self._windows = []
        stub_scanner_probes(self)  # these tests may pump the main loop

    def tearDown(self):
        for window in self._windows:
            window._live.cancel()  # never let a timer outlive the test
            window.destroy()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def make_window(self):
        window = PreviewWindow(settings=Settings(path=self.tmp / "settings.json"))
        self._windows.append(window)
        window._canvas.set_preview(None, (600, 300), (200.0, 300.0))
        index = window._canvas.add_exposure_px((0, 0, 100, 100))
        window._canvas.set_selected(index)
        return window

    def apply(self, window, capture):
        toasts = []
        with mock.patch.object(window, "show_toast", toasts.append, create=True):
            window.apply_saved_settings(str(capture))
        return toasts


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class SidecarSeamTests(_SidecarWindowCase):
    """Load Settings from Capture (issue #74) with a non-legacy op present."""

    def test_sidecar_with_a_non_legacy_op_loads(self):
        capture = write_capture(self.tmp / "saved.tiff")
        before = capture.read_bytes()
        recipe_module.save_sidecar(
            recipe_module.Recipe(ops=[RETOUCH_OP, LEVELS_OP]), capture
        )
        window = self.make_window()

        toasts = self.apply(window, capture)

        exposure = window._canvas.exposures[0]
        self.assertEqual(exposure["levels"], (10, 1.4, 240))
        self.assertEqual(
            toasts,
            [
                preview_window_module.SETTINGS_LOADED_PARTIAL.format(
                    name="saved.tiff", tools="retouch"
                )
            ],
        )
        # Originals are never modified: the capture's bytes are unchanged.
        self.assertEqual(capture.read_bytes(), before)

    def test_sidecar_with_only_a_non_legacy_op_loads_the_defaults(self):
        capture = write_capture(self.tmp / "saved.tiff")
        recipe_module.save_sidecar(recipe_module.Recipe(ops=[RETOUCH_OP]), capture)
        window = self.make_window()

        toasts = self.apply(window, capture)

        exposure = window._canvas.exposures[0]
        self.assertEqual(exposure["levels"], (0, 1.0, 255))
        self.assertEqual(exposure["sharpen"], 0.0)
        self.assertEqual(
            toasts,
            [
                preview_window_module.SETTINGS_LOADED_PARTIAL.format(
                    name="saved.tiff", tools="retouch"
                )
            ],
        )

    def test_sidecar_with_round_2_ops_loads(self):
        """The acceptance check on real round-2 ops, not only retouch.

        A sidecar written by the Edit pane with a curve (#78) and red
        levels overrides (#77) loads: the master levels and sharpen reach
        the exposure's keys, the curve and the red values its
        ``extra_ops`` (issue #158), so nothing is left out and the toast
        names nothing; the capture's bytes are unchanged.
        """
        capture = write_capture(self.tmp / "round2.tiff")
        before = capture.read_bytes()
        recipe_module.save_sidecar(
            recipe_module.Recipe(
                ops=[
                    dict(LEVELS_OP, r=[40, 1.0, 200]),
                    {"op": "curves", "v": 1,
                     "master": [[0, 0], [128, 100], [255, 255]]},
                    {"op": "sharpen", "v": 1, "amount": 1.5},
                ]
            ),
            capture,
        )
        window = self.make_window()

        toasts = self.apply(window, capture)

        exposure = window._canvas.exposures[0]
        self.assertEqual(exposure["levels"], (10, 1.4, 240))
        self.assertEqual(exposure["sharpen"], 1.5)
        self.assertNotIn("curves", exposure)
        self.assertEqual(
            [op["op"] for op in exposure["extra_ops"]], ["levels", "curves"]
        )
        self.assertEqual(exposure["extra_ops"][0]["r"], [40, 1.0, 200])
        self.assertEqual(toasts, ["Settings loaded from round2.tiff"])
        self.assertEqual(capture.read_bytes(), before)

    def test_corrupt_sidecar_still_falls_back(self):
        capture = write_capture(self.tmp / "saved.tiff")
        recipe_module.sidecar_path(capture).write_text("{bad", encoding="utf-8")
        window = self.make_window()
        window._canvas.exposures[0]["sharpen"] = 3.0

        toasts = self.apply(window, capture)

        self.assertEqual(window._canvas.exposures[0]["sharpen"], 0.0)
        self.assertIn("could not be read — using defaults", toasts[0])

    def test_film_look_at_partial_strength_loads_at_full_strength(self):
        """Issue #300: a look below full strength no longer drops the file.

        An exposure holds a look at full strength only, so it loads at
        full strength and the toast says so (River, 2026-12-21).
        ``tests/test_load_partial_film_look.py`` covers the rest.
        """
        capture = write_capture(self.tmp / "saved.tiff")
        recipe_module.save_sidecar(
            recipe_module.Recipe(
                ops=[
                    {
                        "op": "film_look",
                        "v": 1,
                        "profile": filmprofiles.PROFILES[0]["id"],
                        "strength": 0.5,
                    }
                ]
            ),
            capture,
        )
        window = self.make_window()

        toasts = self.apply(window, capture)

        self.assertEqual(
            window._canvas.exposures[0]["profile"], filmprofiles.PROFILES[0]["id"]
        )
        self.assertEqual(
            toasts,
            [
                "Settings loaded from saved.tiff — film profile "
                f"{filmprofiles.PROFILES[0]['name']} loaded at full strength "
                "(saved at 50%)"
            ],
        )

    def test_legacy_only_sidecar_loads_as_before(self):
        capture = write_capture(self.tmp / "saved.tiff")
        recipe_module.save_sidecar(
            recipe_module.exposure_to_recipe({"levels": (10, 1.4, 240), "sharpen": 2.0}),
            capture,
        )
        window = self.make_window()

        toasts = self.apply(window, capture)

        exposure = window._canvas.exposures[0]
        self.assertEqual(exposure["levels"], (10, 1.4, 240))
        self.assertEqual(exposure["sharpen"], 2.0)
        # Unchanged wording: nothing was left out, so nothing is named.
        self.assertEqual(toasts, ["Settings loaded from saved.tiff"])


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class SaveSeamTests(_SidecarWindowCase):
    """Save Settings to Capture keeps the tools this window cannot express."""

    def save(self, window, capture, **settings):
        exposure = window._canvas.exposures[0]
        exposure["capture_path"] = str(capture)
        exposure.update(settings)
        toasts = []
        with mock.patch.object(window, "show_toast", toasts.append, create=True):
            window._on_save_recipe(None)
        return toasts

    def saved_ops(self, capture):
        return recipe_module.load(recipe_module.sidecar_path(capture)).ops

    def test_save_keeps_edit_pane_retouch_from_the_existing_sidecar(self):
        capture = write_capture(self.tmp / "saved.tiff")
        before = capture.read_bytes()
        recipe_module.save_sidecar(
            recipe_module.Recipe(ops=[RETOUCH_OP, LEVELS_OP]), capture
        )
        window = self.make_window()

        toasts = self.save(window, capture, sharpen=2.0)

        ops = self.saved_ops(capture)
        # retouch kept untouched; the window's own settings (sharpen on,
        # levels off) replace the old legacy ops.
        self.assertEqual([op["op"] for op in ops], ["retouch", "sharpen"])
        self.assertEqual(ops[0], recipe_module.Recipe(ops=[RETOUCH_OP]).ops[0])
        self.assertEqual(
            toasts,
            [
                preview_window_module.SETTINGS_SAVED_KEPT.format(
                    name="saved.tiff", tools="retouch"
                )
            ],
        )
        # Originals are never modified: the capture's bytes are unchanged.
        self.assertEqual(capture.read_bytes(), before)

    def test_load_then_save_round_trip_keeps_retouch(self):
        """The reviewed scenario: load a retouched sidecar, then save it back."""
        capture = write_capture(self.tmp / "saved.tiff")
        recipe_module.save_sidecar(
            recipe_module.Recipe(ops=[RETOUCH_OP, LEVELS_OP]), capture
        )
        window = self.make_window()

        self.apply(window, capture)
        self.save(window, capture)

        self.assertEqual(
            [op["op"] for op in self.saved_ops(capture)], ["retouch", "levels"]
        )

    def test_save_without_an_existing_sidecar_is_unchanged(self):
        capture = write_capture(self.tmp / "saved.tiff")
        window = self.make_window()

        toasts = self.save(window, capture, sharpen=2.0)

        self.assertEqual([op["op"] for op in self.saved_ops(capture)], ["sharpen"])
        self.assertEqual(toasts, ["Settings saved beside saved.tiff"])

    def test_save_over_a_legacy_only_sidecar_is_unchanged(self):
        capture = write_capture(self.tmp / "saved.tiff")
        recipe_module.save_sidecar(recipe_module.Recipe(ops=[LEVELS_OP]), capture)
        window = self.make_window()

        toasts = self.save(window, capture, sharpen=2.0)

        self.assertEqual([op["op"] for op in self.saved_ops(capture)], ["sharpen"])
        self.assertEqual(toasts, ["Settings saved beside saved.tiff"])

    def test_save_writes_the_panel_tools_the_exposure_cannot_store(self):
        """Review fix: what the window shows is what the file holds.

        Scans apply those tools too since issue #158, so the toast no
        longer says they are not applied.
        """
        capture = write_capture(self.tmp / "saved.tiff")
        before = capture.read_bytes()
        window = self.make_window()
        window._adjust_panel.set_recipe(
            recipe_module.Recipe(ops=[RETOUCH_OP, LEVELS_OP])
        )
        window._on_adjustments_changed(window._adjust_panel)

        toasts = self.save(window, capture)

        ops = self.saved_ops(capture)
        self.assertEqual([op["op"] for op in ops], ["retouch", "levels"])
        self.assertEqual(toasts, ["Settings saved beside saved.tiff"])
        self.assertEqual(capture.read_bytes(), before)

    def test_panel_tool_wins_over_the_same_tool_in_the_existing_sidecar(self):
        capture = write_capture(self.tmp / "saved.tiff")
        old_retouch = dict(RETOUCH_OP, strokes=[
            {"mode": "heal", "points": [[0.1, 0.1]], "radius": 0.05, "hardness": 0.5}
        ])
        recipe_module.save_sidecar(recipe_module.Recipe(ops=[old_retouch]), capture)
        window = self.make_window()
        window._adjust_panel.set_recipe(recipe_module.Recipe(ops=[RETOUCH_OP]))

        toasts = self.save(window, capture)

        ops = self.saved_ops(capture)
        self.assertEqual([op["op"] for op in ops], ["retouch"])  # no duplicate
        self.assertEqual(ops[0], recipe_module.Recipe(ops=[RETOUCH_OP]).ops[0])
        # Nothing was kept from the old file, so nothing is named.
        self.assertEqual(toasts, ["Settings saved beside saved.tiff"])

    def test_a_curve_drawn_in_the_window_is_saved(self):
        """Issue #78 + review fix: the curve reaches the sidecar.

        Scans apply it too since issue #158, so the toast says nothing
        about it.
        """
        capture = write_capture(self.tmp / "saved.tiff")
        window = self.make_window()
        with mock.patch.object(window, "_request_live_preview"):
            # "Light S" is dropdown entry 2 (0 is the Preset… placeholder).
            window._adjust_panel.tools["curves"].preset_dropdown.set_selected(2)

        toasts = self.save(window, capture, sharpen=2.0)

        self.assertEqual(
            [op["op"] for op in self.saved_ops(capture)], ["curves", "sharpen"]
        )
        self.assertEqual(toasts, ["Settings saved beside saved.tiff"])

    def test_saved_message_joins_its_parts(self):
        message = preview_window_module._saved_message(
            "a.tiff", ["retouch"], backup="a.tiff.lumenosity.unreadable-1.json"
        )
        self.assertEqual(
            message,
            "Settings saved beside a.tiff — the settings file this version "
            "could not read was kept as a.tiff.lumenosity.unreadable-1.json — "
            "kept from the existing settings: retouch",
        )
        self.assertEqual(
            preview_window_module._saved_message("a.tiff", []),
            "Settings saved beside a.tiff",
        )
        # Issue #158: scans apply every tool the window shows, so the
        # "not applied to scans" part is gone.
        self.assertFalse(hasattr(preview_window_module, "SAVED_UNAPPLIED_PART"))

    def test_save_over_an_unreadable_sidecar_keeps_its_bytes(self):
        # Before issue #144 this overwrote the unreadable file. Now its
        # bytes move to a backup the toast names, and the save goes on.
        capture = write_capture(self.tmp / "saved.tiff")
        sidecar = recipe_module.sidecar_path(capture)
        sidecar.write_text("{not json", encoding="utf-8")
        window = self.make_window()

        toasts = self.save(window, capture, sharpen=2.0)

        self.assertEqual([op["op"] for op in self.saved_ops(capture)], ["sharpen"])
        backup = self.tmp / "saved.tiff.lumenosity.unreadable-1.json"
        self.assertEqual(backup.read_text(encoding="utf-8"), "{not json")
        self.assertEqual(
            toasts,
            [
                "Settings saved beside saved.tiff — the settings file this "
                "version could not read was kept as "
                "saved.tiff.lumenosity.unreadable-1.json"
            ],
        )


#: A levels op with a red override (issue #77).
LEVELS_RED_OP = {
    "op": "levels", "v": 1, "black": 10, "mid": 1.4, "white": 240,
    "r": [40, 1.0, 200],
}


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class PerChannelLevelsSeamTests(unittest.TestCase):
    """Issue #77: the seam helpers keep R/G/B overrides off the master keys."""

    def test_legacy_recipe_keeps_only_the_master_levels(self):
        full = recipe_module.Recipe(ops=[LEVELS_RED_OP])
        kept = preview_window_module._legacy_exposure_recipe(full)
        self.assertEqual(kept.ops, recipe_module.Recipe(ops=[LEVELS_OP]).ops)
        self.assertIn("r", full.ops[0])  # the source is never mutated

    def test_dropped_labels_name_per_channel_levels(self):
        label = preview_window_module.PER_CHANNEL_LEVELS_LABEL
        self.assertEqual(
            preview_window_module._dropped_tool_labels(
                recipe_module.Recipe(ops=[RETOUCH_OP, LEVELS_RED_OP])
            ),
            ["retouch", label],
        )
        # A levels op whose overrides are all None is master-only.
        follow = dict(LEVELS_OP, r=None, g=None, b=None)
        self.assertEqual(
            preview_window_module._dropped_tool_labels(
                recipe_module.Recipe(ops=[follow])
            ),
            [],
        )

    def test_with_kept_ops_drops_overrides_the_window_showed(self):
        """Issue #158: R/G/B values the window showed are not kept back."""
        new = recipe_module.Recipe(
            ops=[{"op": "levels", "v": 1, "black": 5, "mid": 1.0, "white": 250}]
        )
        existing = recipe_module.Recipe(ops=[LEVELS_RED_OP])
        merged = preview_window_module._with_kept_ops(new, existing, SHOWN_ALL)
        self.assertEqual(merged.ops, new.ops)
        self.assertEqual(
            preview_window_module._kept_labels(new, existing, SHOWN_ALL), []
        )

    def test_with_kept_ops_moves_overrides_onto_the_new_master(self):
        """R/G/B values the window never showed are kept (#245 assumption 5)."""
        new = recipe_module.Recipe(
            ops=[{"op": "levels", "v": 1, "black": 5, "mid": 1.0, "white": 250}]
        )
        existing = recipe_module.Recipe(ops=[LEVELS_RED_OP])
        merged = preview_window_module._with_kept_ops(new, existing, SHOWN_NOTHING)
        self.assertEqual(len(merged.ops), 1)
        self.assertEqual(merged.ops[0]["black"], 5)   # master from the exposure
        self.assertEqual(merged.ops[0]["white"], 250)
        self.assertEqual(merged.ops[0]["r"], [40, 1.0, 200])  # override kept
        self.assertNotIn("r", new.ops[0])  # inputs never mutated

    def test_with_kept_ops_adds_a_master_identity_levels_for_overrides(self):
        """Never-shown R/G/B values go onto a master-identity ``levels`` op."""
        new = recipe_module.Recipe(ops=[{"op": "sharpen", "v": 1, "amount": 2.0}])
        existing = recipe_module.Recipe(ops=[LEVELS_RED_OP])
        merged = preview_window_module._with_kept_ops(new, existing, SHOWN_NOTHING)
        self.assertEqual([op["op"] for op in merged.ops], ["levels", "sharpen"])
        levels_op = merged.ops[0]
        self.assertEqual(
            (levels_op["black"], levels_op["mid"], levels_op["white"]),
            (0, 1.0, 255),
        )
        self.assertEqual(levels_op["r"], [40, 1.0, 200])


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class PerChannelLevelsWindowTests(_SidecarWindowCase):
    """Issue #77 through the real window: load, save and the panel path."""

    def save(self, window, capture, **settings):
        exposure = window._canvas.exposures[0]
        exposure["capture_path"] = str(capture)
        exposure.update(settings)
        toasts = []
        with mock.patch.object(window, "show_toast", toasts.append, create=True):
            window._on_save_recipe(None)
        return toasts

    def test_load_applies_the_master_and_the_per_channel_levels(self):
        """Issue #158: the R/G/B values load too, and scans apply them."""
        capture = write_capture(self.tmp / "saved.tiff")
        before = capture.read_bytes()
        recipe_module.save_sidecar(recipe_module.Recipe(ops=[LEVELS_RED_OP]), capture)
        window = self.make_window()

        toasts = self.apply(window, capture)

        exposure = window._canvas.exposures[0]
        self.assertEqual(exposure["levels"], (10, 1.4, 240))
        self.assertEqual(exposure["extra_ops"][0]["r"], [40, 1.0, 200])
        self.assertEqual(
            window._adjust_panel.get_recipe().ops[0]["r"], [40, 1.0, 200]
        )
        self.assertEqual(toasts, ["Settings loaded from saved.tiff"])
        self.assertEqual(capture.read_bytes(), before)

    def test_save_keeps_saved_overrides_the_window_never_showed(self):
        """#245 assumption 5 (River, 2026-12-21): the saved red is kept.

        The window never showed a red override for this exposure (it
        was set in the Edit pane), so Save Settings to Capture keeps it
        on the window's master levels and names it in the toast.
        """
        capture = write_capture(self.tmp / "saved.tiff")
        recipe_module.save_sidecar(recipe_module.Recipe(ops=[LEVELS_RED_OP]), capture)
        window = self.make_window()

        toasts = self.save(window, capture, levels=(5, 1.0, 250))

        saved = recipe_module.load(recipe_module.sidecar_path(capture)).ops
        self.assertEqual(len(saved), 1)
        self.assertEqual((saved[0]["black"], saved[0]["white"]), (5, 250))
        self.assertEqual(saved[0]["r"], LEVELS_RED_OP["r"])
        self.assertEqual(
            toasts,
            [
                preview_window_module.SETTINGS_SAVED_KEPT.format(
                    name="saved.tiff",
                    tools=preview_window_module.PER_CHANNEL_LEVELS_LABEL,
                )
            ],
        )

    def test_overrides_drawn_in_the_window_are_saved(self):
        """Review fix: per-channel values in the panel reach the sidecar.

        Scans apply them too since issue #158, so the toast names nothing.
        """
        capture = write_capture(self.tmp / "saved.tiff")
        window = self.make_window()
        window._adjust_panel.set_recipe(recipe_module.Recipe(ops=[LEVELS_RED_OP]))
        window._on_adjustments_changed(window._adjust_panel)

        toasts = self.save(window, capture)

        saved = recipe_module.load(recipe_module.sidecar_path(capture)).ops
        self.assertEqual(saved[0]["r"], [40, 1.0, 200])
        self.assertEqual(saved[0]["black"], 10)
        self.assertEqual(toasts, ["Settings saved beside saved.tiff"])

    def test_panel_channels_win_and_never_shown_channels_are_kept(self):
        """The panel's red wins; the saved green, never shown, is kept.

        #245 assumption 5 (River, 2026-12-21): Save Settings to Capture
        never deletes what the window didn't show, so the green set in
        the Edit pane stays, and the toast names it.
        """
        capture = write_capture(self.tmp / "saved.tiff")
        recipe_module.save_sidecar(
            recipe_module.Recipe(
                ops=[dict(LEVELS_RED_OP, g=[5, 1.0, 250])]  # saved R and G
            ),
            capture,
        )
        window = self.make_window()
        window._adjust_panel.set_recipe(
            recipe_module.Recipe(ops=[dict(LEVELS_OP, r=[60, 1.0, 220])])
        )
        window._on_adjustments_changed(window._adjust_panel)

        toasts = self.save(window, capture)

        saved = recipe_module.load(recipe_module.sidecar_path(capture)).ops[0]
        self.assertEqual(saved["r"], [60, 1.0, 220])   # the panel's red wins
        self.assertEqual(saved["g"], [5, 1.0, 250])    # the saved green stays
        self.assertEqual(
            toasts,
            [
                preview_window_module.SETTINGS_SAVED_KEPT.format(
                    name="saved.tiff",
                    tools=preview_window_module.PER_CHANNEL_LEVELS_LABEL,
                )
            ],
        )

    def test_panel_override_keeps_the_exposure_to_the_master(self):
        window = self.make_window()
        exposure = window._canvas.exposures[0]
        keys_before = set(exposure)
        window._adjust_panel.set_recipe(recipe_module.Recipe(ops=[LEVELS_RED_OP]))

        with mock.patch.object(window, "_request_live_preview") as request:
            window._on_adjustments_changed(window._adjust_panel)

        self.assertEqual(exposure["levels"], (10, 1.4, 240))
        self.assertEqual(set(exposure), keys_before)
        request.assert_called_once_with()
        # The override is kept in extra_ops on an identity master (#158).
        self.assertEqual(
            exposure["extra_ops"],
            [{"op": "levels", "v": 1, "black": 0, "mid": 1.0, "white": 255,
              "r": [40, 1.0, 200]}],
        )
        # The panel (and so the live preview) still holds the override.
        self.assertEqual(
            window._adjust_panel.get_recipe().ops[0]["r"], [40, 1.0, 200]
        )


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class ClippingOverlayWindowTests(_SidecarWindowCase):
    """Issue #77: Show clipping in the Preview window (display only)."""

    def test_toggle_requests_a_live_render(self):
        window = self.make_window()
        with mock.patch.object(window, "_request_live_preview") as request:
            window._adjust_panel.tools["levels"].clipping_toggle.set_active(True)
        request.assert_called_once_with()

    def test_live_result_is_shown_with_the_clipped_pixels_marked(self):
        window = self.make_window()
        window._live_box = (0.0, 0.0, 100.0, 100.0)
        fixture = Image.new("RGB", (2, 1))
        fixture.putdata([(255, 40, 40), (40, 40, 40)])
        shown = []
        with mock.patch.object(
            preview_window_module, "pil_to_texture", side_effect=shown.append
        ), mock.patch.object(window._canvas, "set_overlay"):
            window._on_live_result(fixture)
            with mock.patch.object(window, "_request_live_preview"):
                window._adjust_panel.tools["levels"].clipping_toggle.set_active(True)
            window._on_live_result(fixture)

        self.assertIs(shown[0], fixture)  # off: the render itself
        self.assertEqual(list(shown[1].getdata()), [(0, 0, 255), (40, 40, 40)])
        self.assertEqual(fixture.getpixel((0, 0)), (255, 40, 40))  # untouched


if __name__ == "__main__":
    unittest.main()
