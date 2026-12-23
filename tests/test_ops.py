"""Issue #71 (PAR-01): the edit op registry (studio/ops).

Headless and scanner-free. Covers:

- the registry: the canonical order (film looks after neutral, before
  levels: owner decision, 2026-11-30; retouch strokes right after
  defect repair: decision D1, issue #96), the six ported ops plus the
  retouch op, their labels and the module interface each op declares;
- the per-op contract, driven by each op's ``PARAMS``: identity at
  defaults, inputs left untouched (pixels in memory and a TIFF on disk
  compared before and after), and the ValueError contract;
- delegation: each wrapped op calls the unchanged ``adjust``/``filmprofiles``
  function, with the call shape the preview-window tests rely on (the
  retouch op is native and wraps nothing);
- ``lut()`` for neutral and levels matching ``apply_pil`` exactly;
- ``apply_ops``: order, labels, the same object back for no ops, and
  rejection of bad op lists before anything runs.

Content-aware inpainting (the filmscan venv) is patched out, so smart
heal always takes the in-process path.

Issue: https://github.com/NRC2021/densilume/issues/71

Run from the repo root:

    python3 -m unittest tests.test_ops -v
"""

import hashlib
import math
import os
import random
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import studio.adjust as adjust
import studio.filmprofiles as filmprofiles
import studio.ops as ops

_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None

#: The six ops ported from the pre-recipe code (PAR-01), in canonical
#: order. Pins about the legacy fixture (ACTIVE, WRAPPED, LABELS) iterate
#: this tuple -- never the live registry, which grows with the
#: tone/colour/negative round (PAR-10..36) and later ones.
LEGACY_SIX = ("defect_repair", "neutral", "film_look", "levels", "grain", "sharpen")

#: Non-identity params for each of the six legacy ops.
ACTIVE = {
    "defect_repair": {"sensitivity": 80},
    "retouch": {
        "strokes": [
            {
                "mode": "heal",
                "points": [[0.5, 0.5]],
                "radius": 0.1,
                "hardness": 1.0,
            }
        ]
    },
    "neutral": {"gains": [1.15, 0.95, 0.9]},
    "film_look": {"profile": "portra-400", "strength": 0.6},
    "levels": {"black": 10, "mid": 1.4, "white": 240},
    "grain": {"strength": 3},
    "sharpen": {"amount": 1.5},
}

#: The wrapped function each op must call, as (module, attribute).
#: ``retouch`` is a native op (issue #96) and wraps nothing.
WRAPPED = {
    "defect_repair": (adjust, "smart_heal"),
    "neutral": (adjust, "apply_white_balance"),
    "film_look": (filmprofiles, "apply_profile"),
    "levels": (adjust, "levels"),
    "grain": (adjust, "reduce_grain"),
    "sharpen": (adjust, "unsharp_mask"),
}

LABELS = {
    "defect_repair": "smart heal",
    "retouch": "retouch",
    "neutral": "white balance",
    "film_look": "film profile",
    "levels": "levels",
    "grain": "grain reduction",
    "sharpen": "sharpen",
}


def make_scratch_dir():
    """A private throwaway directory for one test."""
    return Path(tempfile.mkdtemp(prefix="pn-ops-tests-", dir=_SCRATCH_BASE)).resolve()


def scene_rgb(size=(48, 32)):
    """Gradient plus seeded noise plus a few specks, values in 16..239.

    Staying inside 16..239 keeps a full 0<->255 jump out of the image;
    ``scene_speck`` covers that jump (issue #209).
    """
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
        px[x, y] = (239, 239, 239)
    for x in (30, 31, 32):
        px[x, 20] = (16, 16, 16)
    px[40, 5] = (239, 16, 16)
    return image


def scene_l():
    return scene_rgb().convert("L")


def scene_speck(mode="RGB", size=(48, 32)):
    """A 2x2 pure-white speck on pure black (issue #209).

    The full 0<->255 jump that ``scene_rgb`` keeps out: the one input
    where smart heal at sensitivity 0 used to still repair a speck.
    """
    image = Image.new("RGB", size, (0, 0, 0))
    image.paste((255, 255, 255), (20, 12, 22, 14))
    return image.convert(mode)


def scene_rgba():
    """``scene_rgb`` with a varying alpha channel (issue #209)."""
    image = scene_rgb().convert("RGBA")
    w, h = image.size
    alpha = Image.new("L", image.size)
    alpha.putdata([(x * 7 + y * 3) % 256 for y in range(h) for x in range(w)])
    image.putalpha(alpha)
    return image


def rgb_ramp():
    """256x1 RGB ramp, every channel equal to its x."""
    ramp = Image.new("L", (256, 1))
    ramp.putdata(list(range(256)))
    return Image.merge("RGB", (ramp, ramp, ramp))


def invalid_cases(module):
    """Params dicts that must raise ValueError, generated from PARAMS."""
    cases = [
        ("not a dict (list)", []),
        ("not a dict (None)", None),
        ("unknown key", {"bogus": 1}),
    ]
    for param in module.PARAMS:
        name = param.name
        if param.kind in ("int", "number"):
            bad = [param.lo - 1, param.hi + 1, True, "1", None, math.nan, math.inf, -math.inf]
            if param.kind == "int":
                bad.append(param.lo + 0.5)
        elif param.kind == "number3":
            bad = [
                [1.0, 1.0],
                [1.0, 1.0, 1.0, 1.0],
                "abc",
                None,
                5,
                [True, 1.0, 1.0],
                [math.nan, 1.0, 1.0],
                [param.lo - 1, 1.0, 1.0],
                [1.0, 1.0, param.hi + 1],
            ]
        elif param.kind == "bool":
            # True and False are the only valid values.
            bad = [0, 1, "true", "", None, 1.5, [], {}]
        elif param.kind == "points":
            bad = [
                "nope",
                5,
                None,
                True,
                [1.0, 2.0],
                [[1.0, 2.0], "x"],
                [[math.nan, 1.0]],
                [[True, 1.0]],
            ]
            # Entry-count bounds: lo/hi bound how many points, not what
            # they contain (that stays with the op's own validate).
            if param.lo:
                bad.append([[0.0, 0.0]] * (param.lo - 1))
            if param.hi is not None:
                bad.append([[0.0, 0.0]] * (param.hi + 1))
        else:
            bad = ["nope", "", 5, None, True]
        cases.extend((f"{name}={value!r}", {name: value}) for value in bad)
    cases.extend(EXTRA_INVALID.get(module.ID, []))
    return cases


#: Ops with a custom validate declare no Param rows (retouch, issue
#: #96); their bad params are listed here so the ValueError contract
#: runs on them too.
EXTRA_INVALID = {
    "retouch": [
        ("strokes not a list", {"strokes": 5}),
        (
            "stroke empty points",
            {"strokes": [{"mode": "heal", "points": [], "radius": 0.1, "hardness": 1.0}]},
        ),
        (
            "stroke radius out of range",
            {
                "strokes": [
                    {"mode": "heal", "points": [[0.5, 0.5]], "radius": 1.0, "hardness": 1.0}
                ]
            },
        ),
        (
            "offset on heal",
            {
                "strokes": [
                    {
                        "mode": "heal",
                        "points": [[0.5, 0.5]],
                        "radius": 0.1,
                        "hardness": 1.0,
                        "offset": [0.1, 0.1],
                    }
                ]
            },
        ),
        (
            "too many points",
            {
                "strokes": [
                    {
                        "mode": "heal",
                        "points": [[0.5, 0.5]] * 2001,
                        "radius": 0.1,
                        "hardness": 1.0,
                    }
                ]
            },
        ),
    ],
}


class _InpaintOffMixin:
    def setUp(self):
        patcher = mock.patch("studio.inpaint.heal", return_value=None)
        patcher.start()
        self.addCleanup(patcher.stop)


class RegistryTests(unittest.TestCase):
    def test_canonical_order_is_exact(self):
        self.assertEqual(
            ops.CANONICAL_ORDER,
            (
                "geometry",
                "descreen",
                "defect_repair",
                "retouch",
                "invert",
                "neutral",
                "film_look",
                "levels",
                "curves",
                "color_balance",
                "selective_color",
                "to_grey",
                "saturation",
                "adaptive_contrast",
                "grain",
                "noise_reduction",
                "sharpen",
                "densitometer",
            ),
        )

    def test_retouch_sits_right_after_defect_repair(self):
        """Decision D1 (issue #96): strokes act on raw scan pixels."""
        order = ops.CANONICAL_ORDER
        self.assertEqual(
            order[order.index("defect_repair") + 1], "retouch"
        )
        self.assertLess(order.index("retouch"), order.index("invert"))

    def test_film_look_sits_after_neutral_and_before_levels(self):
        """Owner decision 2026-11-30 (ADR-0011), pinned here."""
        order = ops.CANONICAL_ORDER
        self.assertLess(order.index("neutral"), order.index("film_look"))
        self.assertLess(order.index("film_look"), order.index("levels"))

    def test_registry_holds_the_fixture_ops(self):
        """Every fixture op is registered, and everything is canonical.

        Ruling A (2026-12-03), when the PAR-10..36 prep merged the issue
        #96 retouch work: the fixture (LABELS) covers the six ported
        ops plus retouch. Growth-proof: the registry also gains the
        tone/colour/negative ops, so membership is pinned for the
        fixture ops only and shape for everything else (see the
        interface test below).
        """
        self.assertLessEqual(set(LEGACY_SIX) | {"retouch"}, set(LABELS))
        self.assertLessEqual(set(LABELS), set(ops.REGISTRY))
        for op_id in sorted(set(ops.REGISTRY) | set(LABELS)):
            self.assertIn(op_id, ops.CANONICAL_ORDER)

    def test_reserved_slots_are_not_registered(self):
        reserved = set(ops.CANONICAL_ORDER) - set(ops.REGISTRY)
        for op_id in reserved:
            self.assertNotIn(op_id, ops.REGISTRY)
            with self.assertRaises(ValueError):
                ops.get(op_id)
        # With nothing reserved the loop above is vacuous; every id in
        # CANONICAL_ORDER is then registered, which is also fine.
        self.assertEqual(
            reserved, {op_id for op_id in ops.CANONICAL_ORDER if op_id not in ops.REGISTRY}
        )

    def test_unknown_ids_raise_value_error(self):
        for op_id in ("nope", "", None, 5, "Levels"):
            with self.subTest(op_id=op_id), self.assertRaises(ValueError):
                ops.get(op_id)

    def test_each_op_declares_the_interface(self):
        for op_id, module in ops.REGISTRY.items():
            with self.subTest(op=op_id):
                self.assertIs(ops.get(op_id), module)
                self.assertEqual(module.ID, op_id)
                self.assertIsInstance(module.VERSION, int)
                self.assertNotIsInstance(module.VERSION, bool)
                self.assertGreaterEqual(module.VERSION, 1)
                self.assertIsInstance(module.LABEL, str)
                self.assertTrue(module.LABEL)
                # retouch declares no Param rows (custom validate, #96).
                self.assertIsInstance(module.PARAMS, tuple)
                for attr in ("validate", "is_identity", "apply_pil"):
                    self.assertTrue(callable(getattr(module, attr)), attr)
                if op_id in LABELS:
                    self.assertEqual(module.LABEL, LABELS[op_id])
        # The legacy six are frozen at version 1 forever (P4: no bump);
        # retouch is version 1 too (issue #96).
        for op_id in LEGACY_SIX + ("retouch",):
            self.assertEqual(ops.REGISTRY[op_id].VERSION, 1)

    def test_lut_is_offered_by_the_per_channel_ops(self):
        """The legacy fusers must offer lut; anything that offers one
        exposes the three per-channel 256-float tables the render
        engine fuses. New per-channel ops (curves, invert) may add
        themselves without touching this file."""
        with_lut = {op_id for op_id, m in ops.REGISTRY.items() if hasattr(m, "lut")}
        self.assertTrue({"neutral", "levels"} <= with_lut)
        for op_id in sorted(with_lut):
            module = ops.REGISTRY[op_id]
            with self.subTest(op=op_id):
                luts = module.lut(module.validate({}))
                self.assertEqual(len(luts), 3)
                for channel in luts:
                    self.assertEqual(len(channel), 256)
                    for value in channel:
                        self.assertIsInstance(value, float)
                        self.assertTrue(0.0 <= value <= 255.0, value)


class OpContractTests(_InpaintOffMixin, unittest.TestCase):
    def test_defaults_are_valid(self):
        for op_id, module in ops.REGISTRY.items():
            with self.subTest(op=op_id):
                params = module.validate({})
                # retouch declares no Param rows (custom validate, #96).
                declared = [p.name for p in module.PARAMS] or ["strokes"]
                self.assertEqual(declared, list(params))

    def test_defaults_are_identity_for_the_fixture_ops(self):
        """Defaults are identity where the design says so.

        The six ported ops (PAR-01) and retouch (issue #96: no strokes
        is no change) report identity at their defaults. Adapted under
        ruling A (2026-12-03) from the #96-era "every registered op"
        pin, which the tone/colour/negative round breaks by design:
        invert (PAR-30) is never identity, and the densitometer
        (PAR-14) reports False while leaving pixels alone. Newer ops
        pin their own default semantics in their own tests.
        """
        for op_id in LEGACY_SIX + ("retouch",):
            with self.subTest(op=op_id):
                self.assertTrue(ops.REGISTRY[op_id].is_identity({}))

    def test_active_params_are_not_identity(self):
        for op_id, params in ACTIVE.items():
            with self.subTest(op=op_id):
                self.assertIn(op_id, ops.REGISTRY)
                self.assertFalse(ops.REGISTRY[op_id].is_identity(params))

    def test_identity_params_return_a_new_equal_image(self):
        """When an op reports identity the pixels must come back equal.

        The converse is deliberately not asserted: the densitometer
        (PAR-14) reports ``is_identity`` False while leaving the pixels
        alone, and an inversion op (PAR-30) is never identity.

        Issue #209 adds the pure-white speck on pure black (smart heal
        at sensitivity 0 used to repair it) and RGBA scenes. "L" and
        "RGB" come back as they are; any other mode comes back as the
        input converted to RGB, the same mode as at a non-zero setting
        (grain reduction and film looks at 0 used to keep RGBA).
        """
        for op_id, module in ops.REGISTRY.items():
            params = module.validate({})
            if not module.is_identity(params):
                continue
            scenes = (
                ("gradient", scene_rgb()),
                ("gradient", scene_l()),
                ("gradient", scene_rgba()),
                ("white speck on black", scene_speck("RGB")),
                ("white speck on black", scene_speck("L")),
                ("white speck on black", scene_speck("RGBA")),
            )
            for scene, image in scenes:
                if image.mode in ("L", "RGB"):
                    expected = image
                else:
                    expected = image.convert("RGB")
                with self.subTest(op=op_id, scene=scene, mode=image.mode):
                    out = module.apply_pil(image, params)
                    self.assertIsNot(out, image)
                    self.assertEqual(out.mode, expected.mode)
                    self.assertEqual(out.size, image.size)
                    self.assertEqual(out.tobytes(), expected.tobytes())
                    if op_id in ACTIVE:
                        active = module.apply_pil(image, ACTIVE[op_id])
                        self.assertEqual(out.mode, active.mode)

    def test_apply_pil_returns_a_new_image_in_the_same_shape(self):
        for op_id, module in ops.REGISTRY.items():
            for image in (scene_rgb(), scene_l()):
                with self.subTest(op=op_id, mode=image.mode):
                    out = module.apply_pil(image, {})
                    self.assertIsNot(out, image)
                    self.assertEqual(out.mode, image.mode)
                    self.assertEqual(out.size, image.size)

    def test_inputs_are_never_modified_in_memory(self):
        for op_id, module in ops.REGISTRY.items():
            for image in (scene_rgb(), scene_l()):
                with self.subTest(op=op_id, mode=image.mode):
                    before = image.tobytes()
                    params = dict(ACTIVE.get(op_id, module.validate({})))
                    params_before = repr(params)
                    out = module.apply_pil(image, params)
                    self.assertIsNot(out, image)
                    self.assertEqual(image.tobytes(), before)
                    self.assertEqual(repr(params), params_before)

    def test_original_file_on_disk_is_byte_identical_after_every_op(self):
        scratch = make_scratch_dir()
        self.addCleanup(shutil.rmtree, scratch, True)
        path = scratch / "original.tiff"
        scene_rgb().save(path, format="TIFF")
        before = hashlib.sha256(path.read_bytes()).hexdigest()
        for op_id, module in ops.REGISTRY.items():
            with self.subTest(op=op_id):
                with Image.open(path) as image:
                    module.apply_pil(image, module.validate({}))
                self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), before)

    def test_value_error_contract(self):
        image = scene_rgb()
        for op_id, module in ops.REGISTRY.items():
            for label, params in invalid_cases(module):
                with self.subTest(op=op_id, case=label):
                    with self.assertRaises(ValueError):
                        module.validate(params)
                    with self.assertRaises(ValueError):
                        module.apply_pil(image, params)
                    with self.assertRaises(ValueError):
                        module.is_identity(params)

    def test_levels_black_must_stay_below_white(self):
        module = ops.get("levels")
        for params in ({"black": 200, "white": 100}, {"black": 100, "white": 100}):
            with self.subTest(params=params), self.assertRaises(ValueError):
                module.validate(params)

    def test_unknown_profile_is_a_value_error_not_a_key_error(self):
        with self.assertRaises(ValueError):
            ops.get("film_look").apply_pil(scene_rgb(), {"profile": "nope", "strength": 1.0})

    def test_every_catalog_profile_is_a_valid_choice(self):
        for profile in filmprofiles.PROFILES:
            with self.subTest(profile=profile["id"]):
                ops.get("film_look").validate({"profile": profile["id"]})

    def test_values_are_normalised(self):
        self.assertEqual(ops.get("grain").validate({"strength": 3.0}), {"strength": 3})
        self.assertIsInstance(ops.get("grain").validate({"strength": 3.0})["strength"], int)
        self.assertEqual(ops.get("sharpen").validate({"amount": 1}), {"amount": 1.0})
        self.assertIsInstance(ops.get("sharpen").validate({"amount": 1})["amount"], float)
        self.assertEqual(
            ops.get("neutral").validate({"gains": (1, 2, 0.5)}), {"gains": [1.0, 2.0, 0.5]}
        )
        self.assertEqual(
            ops.get("levels").validate({"black": 10.0, "mid": 2, "white": 200.0}),
            {"black": 10, "mid": 2.0, "white": 200},
        )


class DelegationTests(_InpaintOffMixin, unittest.TestCase):
    """The six wrapped ops delegate to unchanged adjust/filmprofiles code.

    ``retouch`` is native and wraps nothing (issue #96). Driven from
    the WRAPPED/direct fixture maps (the legacy contract), not the live
    registry: newer ops own their own math and their own test modules.
    """

    def test_output_matches_the_wrapped_function(self):
        direct = {
            "defect_repair": lambda im: adjust.smart_heal(im, 80),
            "neutral": lambda im: adjust.apply_white_balance(im, (1.15, 0.95, 0.9)),
            "film_look": lambda im: filmprofiles.apply_profile(im, "portra-400", 0.6),
            "levels": lambda im: adjust.levels(im, 10, 1.4, 240),
            "grain": lambda im: adjust.reduce_grain(im, 3),
            "sharpen": lambda im: adjust.unsharp_mask(im, amount=1.5),
        }
        for op_id in WRAPPED:
            module = ops.get(op_id)
            for image in (scene_rgb(), scene_l()):
                with self.subTest(op=op_id, mode=image.mode):
                    out = module.apply_pil(image, ACTIVE[op_id])
                    expected = direct[op_id](image)
                    self.assertEqual(out.mode, expected.mode)
                    self.assertEqual(out.tobytes(), expected.tobytes())

    def test_each_op_calls_through_the_module_attribute(self):
        image = scene_rgb()
        for op_id in WRAPPED:
            module = ops.get(op_id)
            owner, attr = WRAPPED[op_id]
            with self.subTest(op=op_id):
                with mock.patch.object(owner, attr, return_value="sentinel") as fake:
                    self.assertEqual(module.apply_pil(image, ACTIVE[op_id]), "sentinel")
                fake.assert_called_once()
                self.assertIs(fake.call_args.args[0], image)

    def test_retouch_wraps_nothing_and_renders_itself(self):
        """Issue #96: the retouch op has no delegated adjust function."""
        self.assertNotIn("retouch", WRAPPED)
        image = scene_rgb()
        before = image.tobytes()
        out = ops.get("retouch").apply_pil(image, ACTIVE["retouch"])
        self.assertIsNot(out, image)
        self.assertEqual(image.tobytes(), before)

    def test_call_shapes_the_preview_window_tests_rely_on(self):
        image = scene_rgb()
        with mock.patch.object(adjust, "smart_heal") as fake:
            ops.get("defect_repair").apply_pil(image, {"sensitivity": 80})
        self.assertEqual(fake.call_args.args, (image, 80.0))
        self.assertEqual(fake.call_args.kwargs, {})

        with mock.patch.object(adjust, "unsharp_mask") as fake:
            ops.get("sharpen").apply_pil(image, {"amount": 1.5})
        self.assertEqual(fake.call_args.args, (image,))
        self.assertEqual(fake.call_args.kwargs, {"amount": 1.5})

        with mock.patch.object(filmprofiles, "apply_profile") as fake:
            ops.get("film_look").apply_pil(image, {"profile": "hp5-plus", "strength": 1.0})
        self.assertEqual(fake.call_args.args, (image, "hp5-plus", 1.0))

        with mock.patch.object(adjust, "levels") as fake:
            ops.get("levels").apply_pil(image, {"black": 10, "mid": 2.0, "white": 240})
        self.assertEqual(fake.call_args.args, (image, 10, 2.0, 240))

    def test_invalid_params_never_reach_the_wrapped_function(self):
        with mock.patch.object(adjust, "reduce_grain") as fake:
            with self.assertRaises(ValueError):
                ops.get("grain").apply_pil(scene_rgb(), {"strength": 8})
        fake.assert_not_called()


class LutTests(unittest.TestCase):
    PARAM_SETS = {
        "neutral": [{}, {"gains": [1.15, 0.95, 0.9]}, {"gains": [2.5, 0.0, 0.4]}, {"gains": [255, 1, 1]}],
        "levels": [
            {},
            {"black": 10, "mid": 1.4, "white": 240},
            {"black": 0, "mid": 0.1, "white": 1},
            {"black": 254, "mid": 10.0, "white": 255},
            {"black": 30, "mid": 0.5, "white": 200},
        ],
    }

    def test_lut_shape_and_range(self):
        for op_id, sets in self.PARAM_SETS.items():
            for params in sets:
                with self.subTest(op=op_id, params=params):
                    luts = ops.get(op_id).lut(params)
                    self.assertEqual(len(luts), 3)
                    for channel in luts:
                        self.assertEqual(len(channel), 256)
                        for value in channel:
                            self.assertIsInstance(value, float)
                            self.assertTrue(0.0 <= value <= 255.0, value)

    def test_rounded_lut_reproduces_apply_pil(self):
        ramp = rgb_ramp()
        for op_id, sets in self.PARAM_SETS.items():
            module = ops.get(op_id)
            for params in sets:
                with self.subTest(op=op_id, params=params):
                    table = [int(round(v)) for channel in module.lut(params) for v in channel]
                    self.assertEqual(
                        ramp.point(table).tobytes(), module.apply_pil(ramp, params).tobytes()
                    )

    def test_lut_validates(self):
        with self.assertRaises(ValueError):
            ops.get("levels").lut({"black": 200, "white": 100})
        with self.assertRaises(ValueError):
            ops.get("neutral").lut({"gains": [1, 1]})


class ApplyOpsTests(_InpaintOffMixin, unittest.TestCase):
    def test_no_ops_returns_the_same_object(self):
        image = scene_rgb()
        out, steps = ops.apply_ops(image, [])
        self.assertIs(out, image)
        self.assertEqual(steps, [])

    def test_ops_run_in_order_with_labels(self):
        image = scene_rgb()
        before = image.tobytes()
        recipe_ops = [
            {"op": "neutral", "v": 1, "gains": [1.15, 0.95, 0.9]},
            {"op": "levels", "v": 1, "black": 10, "mid": 1.4, "white": 240},
            {"op": "sharpen", "v": 1, "amount": 1.5},
        ]
        out, steps = ops.apply_ops(image, recipe_ops)
        self.assertEqual(steps, ["white balance", "levels", "sharpen"])
        expected = adjust.unsharp_mask(
            adjust.levels(adjust.apply_white_balance(image, (1.15, 0.95, 0.9)), 10, 1.4, 240),
            amount=1.5,
        )
        self.assertEqual(out.tobytes(), expected.tobytes())
        self.assertEqual(image.tobytes(), before)
        self.assertEqual(ops.step_labels(recipe_ops), steps)

    def test_identity_ops_still_run_and_report(self):
        """An op in the list always runs, as the pre-recipe code did."""
        image = scene_rgb()
        out, steps = ops.apply_ops(image, [{"op": "neutral", "v": 1, "gains": [1, 1, 1]}])
        self.assertIsNot(out, image)
        self.assertEqual(steps, ["white balance"])
        self.assertEqual(out.tobytes(), image.tobytes())

    def test_all_fixture_ops_in_canonical_order(self):
        # Frozen fixture (ACTIVE), not the live registry: newer ops
        # join the registry without changing what this pin proves (the
        # fixture ops -- the six ported ops plus retouch -- keep their
        # canonical order and their step labels). Adapted under ruling
        # A (2026-12-03) from the #96-era registry-driven form, which
        # PAR-10..36 breaks as soon as another op registers.
        recipe_ops = [{"op": op_id, "v": 1, **ACTIVE[op_id]} for op_id in ops.CANONICAL_ORDER if op_id in ACTIVE]
        _out, steps = ops.apply_ops(scene_rgb(), recipe_ops)
        self.assertEqual(
            steps,
            [
                "smart heal",
                "retouch",
                "white balance",
                "film profile",
                "levels",
                "grain reduction",
                "sharpen",
            ],
        )

    def test_bad_op_lists_raise_before_anything_runs(self):
        cases = {
            "not a list": {"op": "grain", "v": 1},
            "out of order": [
                {"op": "levels", "v": 1},
                {"op": "film_look", "v": 1},
            ],
            "neutral after film_look": [
                {"op": "film_look", "v": 1},
                {"op": "neutral", "v": 1},
            ],
            "duplicate": [{"op": "grain", "v": 1}, {"op": "grain", "v": 1}],
            "unknown op": [{"op": "nope", "v": 1}],
            "missing op id": [{"v": 1}],
            "op not a dict": ["grain"],
            "missing version": [{"op": "grain"}],
            "future version": [{"op": "grain", "v": 2}],
            "bool version": [{"op": "grain", "v": True}],
            "string version": [{"op": "grain", "v": "1"}],
            "bad param": [{"op": "grain", "v": 1, "strength": 9}],
            "bad later op": [{"op": "grain", "v": 1, "strength": 3}, {"op": "sharpen", "v": 1, "amount": -1}],
        }
        with mock.patch.object(adjust, "reduce_grain") as fake:
            # A reserved-but-unimplemented id must be rejected before
            # anything runs. Pick one at run time: the reserved set
            # shrinks as the parity round lands ops, and may one day be
            # empty (then the case is simply not applicable).
            reserved = sorted(set(ops.CANONICAL_ORDER) - set(ops.REGISTRY))
            if reserved:
                with self.subTest(case="reserved op"):
                    with self.assertRaises(ValueError):
                        ops.apply_ops(scene_rgb(), [{"op": reserved[0], "v": 1}])
                    with self.assertRaises(ValueError):
                        ops.step_labels([{"op": reserved[0], "v": 1}])
            for label, recipe_ops in cases.items():
                with self.subTest(case=label):
                    with self.assertRaises(ValueError):
                        ops.apply_ops(scene_rgb(), recipe_ops)
                    with self.assertRaises(ValueError):
                        ops.step_labels(recipe_ops)
        fake.assert_not_called()

    def test_validate_op_returns_a_normalised_copy(self):
        op = {"op": "levels", "v": 1, "white": 200.0}
        self.assertEqual(
            ops.validate_op(op), {"op": "levels", "v": 1, "black": 0, "mid": 1.0, "white": 200}
        )
        self.assertEqual(op, {"op": "levels", "v": 1, "white": 200.0})


if __name__ == "__main__":
    unittest.main()
