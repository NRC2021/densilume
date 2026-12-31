"""Shared fixture for tests that build the whole ``StudioWindow`` (issue #176).

Building the window starts the startup checks on worker threads: the
scanner probe (``scanimage -L``), the converter probe, the 48/64-bit
output probe and the noise-reduction probe (issue #97). A test that
builds the window must therefore stub the scanner, output and
noise-reduction probes BEFORE building it (tests never touch the
scanner, and a window test should not start the filmscan venv), and pump
the main loop until the loading overlay has closed before it uses the
panes or the shortcut actions.

The same stubs turn the update check's ``urlopen`` into a tripwire (issue
#389): building the window never starts the check (``StudioApp`` does),
but a test that starts it without its own fake ``urlopen`` fails instead
of contacting GitHub. ``tests.network_guard`` (installed by
``tests/__init__.py``) also refuses any real connection.

Not a test module itself; test files import it as
``from tests.startup_support import …``.

Run the tests that use it from the repo root, e.g.:

    python3 -m unittest tests.test_shortcuts -v
"""

import time
from unittest import mock


def stub_startup_probes(test_case, scanners=(), depth_ids=("8", "16-gray")):
    """Stub the scanner, output-depth and noise-reduction probes for one test.

    ``scanners`` is what ``scanimage -L`` "finds"; ``depth_ids`` is what
    the venv probe "offers"; the noise-reduction probe reports the median
    fallback. Converter probes are stubbed by each test's own fake
    ``get_all_adapters``. The update check is guarded too
    (:func:`guard_update_check`).
    """
    import studio.denoise as denoise_module
    import studio.depth as depth_module
    import studio.ui.scan_page as scan_module

    def noise_reduction_unavailable():
        return {
            "available": False,
            "engine": denoise_module.ENGINE_MEDIAN,
            "reason": denoise_module.REASON_NO_VENV,
        }

    for target, name, stub in (
        (scan_module, "list_scanners", lambda timeout=30: list(scanners)),
        (depth_module, "available_depths", lambda: tuple(depth_ids)),
        (denoise_module, "check", noise_reduction_unavailable),
    ):
        patcher = mock.patch.object(target, name, stub)
        patcher.start()
        test_case.addCleanup(patcher.stop)
    guard_update_check(test_case)


def guard_update_check(test_case):
    """Make the update check's ``urlopen`` a tripwire for one test (issue #389).

    A request is refused (the check fails quietly) and fails the test
    when it ends, saying what to do. A test that wants an answer replaces
    ``studio.update_check.urlopen`` itself, after this. Returns the list
    of addresses the tripwire refused.
    """
    import studio.update_check as update_check_module

    refused = []

    def refuse(request, timeout=None):
        refused.append(getattr(request, "full_url", request))
        raise ConnectionRefusedError("tests never contact GitHub (issue #389)")

    def fail_if_requested():
        if refused:
            raise AssertionError(
                f"the test sent the update check's request to {refused[0]}; "
                "replace studio.update_check.urlopen with a fake (issue #389)"
            )

    test_case.addCleanup(fail_if_requested)
    patcher = mock.patch.object(update_check_module, "urlopen", refuse)
    patcher.start()
    test_case.addCleanup(patcher.stop)
    return refused


def wait_for_startup(window, timeout=10.0):
    """Pump the main loop until the window's loading overlay has closed.

    Returns True when startup finished within ``timeout`` seconds.
    """
    from gi.repository import GLib

    context = GLib.MainContext.default()
    deadline = time.monotonic() + timeout
    while window.is_starting_up():
        if time.monotonic() > deadline:
            return False
        if not context.iteration(False):
            time.sleep(0.001)
    return True
