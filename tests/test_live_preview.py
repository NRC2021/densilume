"""Issue #73 (PAR-03): deterministic live-preview controller tests.

No GTK, scanner or converter tools are involved.

Run from the repo root:

    python3 -m unittest tests.test_live_preview -v
"""

import sys
import unittest
from pathlib import Path

from PIL import Image

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from studio.recipe import Recipe
from studio.ui.live_preview import DEBOUNCE_MS, LivePreviewController


class ControllerHarness:
    def __init__(self, render_fn=None):
        self.timers = []
        self.cancelled = []
        self.workers = []
        self.results = []
        self.errors = []
        self.calls = []
        self.render_fn = render_fn or self._render
        self.controller = LivePreviewController(
            self.results.append,
            self.errors.append,
            render_fn=self.render_fn,
            schedule=self.schedule,
            cancel_timer=self.cancel_timer,
            start_worker=self.workers.append,
            post_to_main=lambda fn, *args: fn(*args),
        )
        self.image = Image.new("RGB", (4, 4), (20, 40, 60))

    def _render(self, image, recipe):
        self.calls.append((image, recipe))
        return f"result-{recipe.ops[0]['amount']}"

    def schedule(self, ms, fn):
        self.timers.append((ms, fn))
        return len(self.timers)

    def cancel_timer(self, timer_id):
        self.cancelled.append(timer_id)

    @staticmethod
    def sharpen(amount):
        return Recipe(ops=[{"op": "sharpen", "v": 1, "amount": amount}])

    def request_and_fire(self, amount=1.0):
        self.controller.request(self.image, self.sharpen(amount))
        self.timers[-1][1]()


class LivePreviewControllerTests(unittest.TestCase):
    def test_debounce_is_120_ms(self):
        harness = ControllerHarness()
        harness.controller.request(harness.image, harness.sharpen(1.0))
        self.assertEqual(DEBOUNCE_MS, 120)
        self.assertEqual(harness.timers[-1][0], 120)

    def test_burst_gives_one_render_with_the_last_recipe(self):
        harness = ControllerHarness()
        for amount in (1.0, 2.0, 3.0):
            harness.controller.request(harness.image, harness.sharpen(amount))
        self.assertEqual(harness.cancelled, [1, 2])
        harness.timers[-1][1]()
        self.assertEqual(len(harness.workers), 1)
        harness.workers[0]()
        self.assertEqual(len(harness.calls), 1)
        self.assertEqual(
            harness.calls[0][1].ops,
            [{"op": "sharpen", "v": 1, "amount": 3.0}],
        )
        self.assertEqual(harness.results, ["result-3.0"])

    def test_stale_result_is_dropped(self):
        harness = ControllerHarness()
        harness.request_and_fire(1.0)
        harness.request_and_fire(2.0)
        harness.workers[0]()
        self.assertEqual(harness.results, [])
        self.assertEqual(harness.controller.dropped, 1)
        harness.workers[1]()
        self.assertEqual(harness.results, ["result-2.0"])

    def test_cancel_drops_in_flight_result(self):
        harness = ControllerHarness()
        harness.request_and_fire(1.0)
        harness.controller.cancel()
        harness.workers[0]()
        self.assertEqual(harness.results, [])
        self.assertEqual(harness.controller.dropped, 1)

    def test_empty_recipe_or_no_image_clears_without_render(self):
        harness = ControllerHarness()
        harness.controller.request(harness.image, Recipe())
        harness.timers[-1][1]()
        harness.controller.request(None, harness.sharpen(1.0))
        harness.timers[-1][1]()
        self.assertEqual(harness.results, [None, None])
        self.assertEqual(harness.calls, [])
        self.assertEqual(harness.workers, [])

    def test_render_error_goes_to_on_error(self):
        def fail(image, recipe):
            raise ValueError("bad")

        harness = ControllerHarness(render_fn=fail)
        harness.request_and_fire(1.0)
        harness.workers[0]()
        self.assertEqual(harness.errors, ["bad"])
        self.assertEqual(harness.results, [])

    def test_recipe_snapshot_ignores_later_edits(self):
        harness = ControllerHarness()
        built = harness.sharpen(1.5)
        harness.controller.request(harness.image, built)
        built.ops[0]["amount"] = 9.0
        harness.timers[-1][1]()
        harness.workers[0]()
        self.assertEqual(harness.calls[0][1].ops[0]["amount"], 1.5)

    def test_tuple_result_is_unwrapped(self):
        marker = object()

        def tuple_result(image, recipe):
            return marker, ["sharpen"]

        harness = ControllerHarness(render_fn=tuple_result)
        harness.request_and_fire(1.0)
        harness.workers[0]()
        self.assertEqual(harness.results, [marker])


if __name__ == "__main__":
    unittest.main()
