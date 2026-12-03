"""Issue #71 (PAR-01): golden test for the recipe port.

Acceptance criterion: over a matrix of exposure settings,
``apply_exposure_adjustments`` gives byte-identical output before and
after the port to the recipe/op path, and ``adjustment_steps`` is
unchanged. The film-look position (after white balance, before levels;
owner decision 2026-11-30) is pinned by the same comparison.

"Before" is a frozen oracle: a verbatim copy of the pre-port code from
commit 5f21aa9 (``studio/ui/histogram_widget.py`` ``clamp_levels`` and
``studio/ui/preview_window.py`` ``adjustment_steps`` /
``apply_exposure_adjustments``), renamed with a ``_legacy_`` prefix.
Committed image hashes were not used: they would vary with the Pillow
version and with whether the filmscan venv's inpainting ran.
Inpainting is patched out here, so smart heal always takes the
in-process path.

- ``RecipePathGoldenTests`` is headless: it runs
  ``ops.apply_ops(image, recipe.exposure_to_recipe(exposure).ops)``.
- ``PreviewWindowGoldenTests`` runs the real preview-window functions
  and needs GTK (it runs in CI).

Issue: https://github.com/NRC2021/densilume/issues/71

Run from the repo root:

    python3 -m unittest tests.test_exposure_golden -v
"""

import itertools
import math
import random
import sys
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from studio import adjust, filmprofiles
import studio.ops as ops
import studio.recipe as recipe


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


# --- Pre-port behaviour (commit 5f21aa9). DO NOT EDIT. -----------------------
# Verbatim copies; only the function names carry a _legacy_ prefix, and
# the histogram widget's MID_MIN/MID_MAX are defined here.

MID_MIN = 0.1
MID_MAX = 10.0


def _legacy_clamp_levels(black, mid, white):
    """Clamp levels to the ``adjust.levels`` input contract.

    Returns ``(black, mid, white)`` as ``(int, float, int)`` with
    black/white ints in 0..255 and ``black < white``, and the mid
    gamma in 0.1..10.0. Out-of-range values clamp: black into 0..254,
    white into 1..255 (pulled to ``black + 1`` when it would not stay
    above black), mid into 0.1..10.0. Raises ValueError on
    non-numeric or non-finite input.
    """
    try:
        black_f = float(black)
        mid_f = float(mid)
        white_f = float(white)
    except (TypeError, ValueError):
        raise ValueError(
            f"levels must be numeric, got ({black!r}, {mid!r}, {white!r})"
        ) from None
    for name, value in (("black", black_f), ("mid", mid_f), ("white", white_f)):
        if not math.isfinite(value):
            raise ValueError(f"{name} must be finite, got {value!r}")

    black_i = min(max(int(round(black_f)), 0), 254)
    white_i = min(max(int(round(white_f)), 1), 255)
    if white_i <= black_i:
        white_i = black_i + 1
    mid_v = min(max(mid_f, MID_MIN), MID_MAX)
    return (black_i, mid_v, white_i)


#: The no-adjustments levels tuple (identity for ``adjust.levels``).
NO_LEVELS = (0, 1.0, 255)


def _legacy_adjustment_steps(exposure):
    """Names of the software adjustments ``exposure`` sets, in order.

    The order is fixed (issue #55): smart heal -> white balance ->
    film profile -> levels -> grain reduction -> sharpen. ``levels``
    counts only when it differs from the identity ``(0, 1.0, 255)``,
    so an untouched exposure sets NO adjustments and NO ``_adjusted``
    file is produced for it.
    """
    steps = []
    if exposure.get("heal"):
        steps.append("smart heal")
    if exposure.get("wb_gains"):
        steps.append("white balance")
    if exposure.get("profile"):
        steps.append("film profile")
    if _legacy_clamp_levels(*tuple(exposure.get("levels") or NO_LEVELS)) != NO_LEVELS:
        steps.append("levels")
    if int(exposure.get("grain") or 0) > 0:
        steps.append("grain reduction")
    if float(exposure.get("sharpen") or 0.0) > 0:
        steps.append("sharpen")
    return steps


def _legacy_apply_exposure_adjustments(image, exposure):
    """Apply an exposure's software adjustments; return (image, steps).

    Each step runs on a NEW image — the input is never mutated or
    closed (originals are sacred). Order is fixed:

    1. ``adjust.smart_heal`` when ``heal`` (with ``heal_sensitivity``)
    2. ``adjust.apply_white_balance`` when ``wb_gains``
    3. ``filmprofiles.apply_profile`` when ``profile``
    4. ``adjust.levels`` when ``levels`` differs from ``(0, 1.0, 255)``
    5. ``adjust.reduce_grain`` when ``grain > 0``
    6. ``adjust.unsharp_mask`` when ``sharpen > 0``

    Returns ``(new_image, steps)`` where ``steps`` lists the applied
    steps in order. With NO adjustments set the input image is
    returned alongside ``[]`` and the caller writes NO file.
    """
    steps = []
    current = image
    if exposure.get("heal"):
        current = adjust.smart_heal(
            current, exposure.get("heal_sensitivity", 50)
        )
        steps.append("smart heal")
    gains = exposure.get("wb_gains")
    if gains:
        current = adjust.apply_white_balance(current, gains)
        steps.append("white balance")
    profile = exposure.get("profile")
    if profile:
        current = filmprofiles.apply_profile(current, profile)
        steps.append("film profile")
    black, mid, white = _legacy_clamp_levels(*tuple(exposure.get("levels") or NO_LEVELS))
    if (black, mid, white) != NO_LEVELS:
        current = adjust.levels(current, black, mid, white)
        steps.append("levels")
    grain = int(exposure.get("grain") or 0)
    if grain > 0:
        current = adjust.reduce_grain(current, grain)
        steps.append("grain reduction")
    sharpen = float(exposure.get("sharpen") or 0.0)
    if sharpen > 0:
        current = adjust.unsharp_mask(current, amount=sharpen)
        steps.append("sharpen")
    return current, steps

# --- end of the frozen oracle -------------------------------------------------


def scene_rgb(size=(48, 32)):
    """Gradient plus seeded noise plus specks for smart heal to find."""
    rng = random.Random(71)
    w, h = size
    image = Image.new("RGB", size)
    pixels = []
    for y in range(h):
        for x in range(w):
            base = 40 + (x * 150) // max(1, w - 1)
            pixels.append(
                tuple(
                    min(239, max(16, base + offset + rng.randint(-24, 24)))
                    for offset in (10, 0, -15 + (y * 30) // max(1, h - 1))
                )
            )
    image.putdata(pixels)
    px = image.load()
    for x, y in ((10, 10), (11, 10), (10, 11), (11, 11)):
        px[x, y] = (250, 250, 250)
    for x in (30, 31, 32):
        px[x, 20] = (5, 5, 5)
    px[40, 5] = (250, 10, 10)
    return image


def default_exposure(**overrides):
    """An exposure dict exactly as PreviewCanvas.make_exposure builds it."""
    exposure = {
        "px": (0.0, 0.0, 100.0, 100.0),
        "mm": (0.0, 0.0, 12.7, 12.7),
        "checked": True,
        "brightness": 0,
        "contrast": 0,
        "multipass": None,
        "levels": (0, 1.0, 255),
        "profile": None,
        "sharpen": 0.0,
        "grain": 0,
        "heal": False,
        "heal_sensitivity": 50,
        "wb_gains": None,
    }
    exposure.update(overrides)
    return exposure


def without(key, **overrides):
    exposure = default_exposure(**overrides)
    del exposure[key]
    return exposure


#: One "on" value per setting, for the all-combinations sweep.
ON = {
    "heal": {"heal": True},
    "wb": {"wb_gains": (1.15, 0.95, 0.9)},
    "profile": {"profile": "portra-400"},
    "levels": {"levels": (10, 1.4, 240)},
    "grain": {"grain": 3},
    "sharpen": {"sharpen": 1.5},
}


def build_matrix():
    """``[(label, exposure)]``: all 64 on/off combinations plus sweeps."""
    cases = []
    names = list(ON)
    for flags in itertools.product((False, True), repeat=len(names)):
        overrides = {}
        for name, on in zip(names, flags):
            if on:
                overrides.update(ON[name])
        label = "+".join(n for n, on in zip(names, flags) if on) or "none"
        cases.append((f"combo:{label}", default_exposure(**overrides)))
    for value in (0, 1, 25, 62.5, 75, 100):
        cases.append(
            (f"heal_sensitivity={value}", default_exposure(heal=True, heal_sensitivity=value))
        )
    cases.append(("heal_sensitivity missing", without("heal_sensitivity", heal=True)))
    for gains in ((1, 1, 1), [1.1, 1.0, 0.9], (2.5, 1, 0.4), (0, 0, 0), ()):
        cases.append((f"wb_gains={gains!r}", default_exposure(wb_gains=gains)))
    for profile in filmprofiles.PROFILES:
        cases.append((f"profile={profile['id']}", default_exposure(profile=profile["id"])))
    cases.append(("profile=''", default_exposure(profile="")))
    for levels in (
        (0, 1.0, 255),
        None,
        (0, 0.5, 255),
        (12, 1, 255),
        (0, 1, 200),
        (-20, 2.5, 300),
        (200, 1, 100),
        (10.4, 1, 20.6),
        (0, 50, 255),
        (0, 0.01, 255),
        [30, 0.7, 220],
    ):
        cases.append((f"levels={levels!r}", default_exposure(levels=levels)))
    cases.append(("levels missing", without("levels")))
    for grain in list(range(8)) + [3.7, None]:
        cases.append((f"grain={grain!r}", default_exposure(grain=grain)))
    for sharpen in (0, 0.0, 0.5, 1, 2.5, 10, None):
        cases.append((f"sharpen={sharpen!r}", default_exposure(sharpen=sharpen)))
    cases.append(
        (
            "everything at maximum",
            default_exposure(
                heal=True,
                heal_sensitivity=100,
                wb_gains=(2.0, 1.5, 0.5),
                profile="tri-x-400",
                levels=(40, 3.0, 200),
                grain=7,
                sharpen=10,
            ),
        )
    )
    return cases


MATRIX = build_matrix()

#: The L-mode subset: nothing, each single setting, and all six.
L_MATRIX = [("combo:none", default_exposure())]
L_MATRIX += [(f"single:{name}", default_exposure(**on)) for name, on in ON.items()]
L_MATRIX.append(
    ("combo:all", default_exposure(**{k: v for on in ON.values() for k, v in on.items()}))
)

#: Settings the pre-port code also rejected (with ValueError, or
#: KeyError for an unknown profile); the new path raises ValueError.
ERROR_CASES = [
    ("grain=8", default_exposure(grain=8)),
    ("sharpen=10.5", default_exposure(sharpen=10.5)),
    ("heal_sensitivity=101", default_exposure(heal=True, heal_sensitivity=101)),
    ("profile=nope", default_exposure(profile="nope")),
    ("wb_gains=(1, 1)", default_exposure(wb_gains=(1, 1))),
    ("wb_gains=(-1, 1, 1)", default_exposure(wb_gains=(-1, 1, 1))),
]


def recipe_path_apply(image, exposure):
    return ops.apply_ops(image, recipe.exposure_to_recipe(exposure).ops)


def recipe_path_steps(exposure):
    return ops.step_labels(recipe.exposure_to_recipe(exposure).ops)


class _GoldenMixin:
    """Shared assertions; subclasses set ``apply`` and ``steps``."""

    def setUp(self):
        patcher = mock.patch("studio.inpaint.heal", return_value=None)
        patcher.start()
        self.addCleanup(patcher.stop)

    def assert_matches_oracle(self, image, label, exposure):
        before = image.tobytes()
        expected, expected_steps = _legacy_apply_exposure_adjustments(image, exposure)
        got, got_steps = self.apply(image, exposure)
        self.assertEqual(got_steps, expected_steps, label)
        self.assertEqual(self.steps(exposure), _legacy_adjustment_steps(exposure), label)
        self.assertEqual(got.mode, expected.mode, label)
        self.assertEqual(got.size, expected.size, label)
        self.assertEqual(got.tobytes(), expected.tobytes(), label)
        if expected is image:
            self.assertIs(got, image, label)
        else:
            self.assertIsNot(got, image, label)
        self.assertEqual(image.tobytes(), before, label)

    def test_rgb_matrix_is_byte_identical(self):
        image = scene_rgb()
        for label, exposure in MATRIX:
            with self.subTest(case=label):
                self.assert_matches_oracle(image, label, exposure)

    def test_l_mode_subset_is_byte_identical(self):
        image = scene_rgb().convert("L")
        for label, exposure in L_MATRIX:
            with self.subTest(case=label):
                self.assert_matches_oracle(image, label, exposure)

    def test_invalid_settings_raise_value_error(self):
        image = scene_rgb()
        for label, exposure in ERROR_CASES:
            with self.subTest(case=label):
                with self.assertRaises((ValueError, KeyError)):
                    _legacy_apply_exposure_adjustments(image, exposure)
                with self.assertRaises(ValueError):
                    self.apply(image, exposure)


class RecipePathGoldenTests(_GoldenMixin, unittest.TestCase):
    apply = staticmethod(recipe_path_apply)
    steps = staticmethod(recipe_path_steps)

    def test_matrix_covers_every_step_and_changes_pixels(self):
        """Guards the guard: the matrix exercises all six legacy ops.

        Owner-authorized improv (2026-12-03, prep for PAR-10..36): the
        expectation used to be EVERY ``ops.REGISTRY`` label. That is
        impossible once the tone/colour/negative round registers more
        ops -- the frozen legacy path above can only ever emit the six
        pre-recipe steps. The oracle bytes are untouched; only this
        coverage guard changed, and it now pins the legacy six.
        """
        image = scene_rgb()
        seen = set()
        for _label, exposure in MATRIX:
            _out, steps = _legacy_apply_exposure_adjustments(image, exposure)
            seen.update(steps)
        # The six exposure ops (issue #96 adds ``retouch``, which an
        # exposure dict can never produce and which is never
        # transferable onto one).
        self.assertEqual(
            seen,
            {
                "smart heal",
                "white balance",
                "film profile",
                "levels",
                "grain reduction",
                "sharpen",
            },
        )
        for name, on in ON.items():
            with self.subTest(setting=name):
                out, _steps = _legacy_apply_exposure_adjustments(image, default_exposure(**on))
                self.assertNotEqual(out.tobytes(), image.tobytes())

    def test_film_look_runs_after_white_balance_and_before_levels(self):
        """Owner decision 2026-11-30, pinned in bytes."""
        image = scene_rgb()
        exposure = default_exposure(
            wb_gains=(1.15, 0.95, 0.9), profile="portra-400", levels=(10, 1.4, 240)
        )
        got, steps = recipe_path_apply(image, exposure)
        self.assertEqual(steps, ["white balance", "film profile", "levels"])
        expected = adjust.levels(
            filmprofiles.apply_profile(
                adjust.apply_white_balance(image, (1.15, 0.95, 0.9)), "portra-400"
            ),
            10,
            1.4,
            240,
        )
        self.assertEqual(got.tobytes(), expected.tobytes())


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class PreviewWindowGoldenTests(_GoldenMixin, unittest.TestCase):
    """The acceptance criterion as written: the real preview-window functions."""

    @staticmethod
    def apply(image, exposure):
        return preview_window_module.apply_exposure_adjustments(image, exposure)

    @staticmethod
    def steps(exposure):
        return preview_window_module.adjustment_steps(exposure)


if __name__ == "__main__":
    unittest.main()
