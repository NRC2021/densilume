"""Shared fixture for tests that build the whole ``StudioWindow`` (issue #176).

Building the window starts the startup checks on worker threads: the
scanner probe (``scanimage -L``), the converter probe and the
48/64-bit output probe. A test that builds the window must therefore
stub the scanner and output probes BEFORE building it (tests never
touch the scanner), and pump the main loop until the loading overlay
has closed before it uses the panes or the shortcut actions.

Not a test module itself; test files import it as
``from tests.startup_support import …``.

Run the tests that use it from the repo root, e.g.:

    python3 -m unittest tests.test_shortcuts -v
"""

import time
from unittest import mock


def stub_startup_probes(test_case, scanners=(), depth_ids=("8", "16-gray")):
    """Stub the scanner and output-depth probes for one test.

    ``scanners`` is what ``scanimage -L`` "finds"; ``depth_ids`` is what
    the venv probe "offers". Converter probes are stubbed by each test's
    own fake ``get_all_adapters``.
    """
    import studio.depth as depth_module
    import studio.ui.scan_page as scan_module

    for target, name, stub in (
        (scan_module, "list_scanners", lambda timeout=30: list(scanners)),
        (depth_module, "available_depths", lambda: tuple(depth_ids)),
    ):
        patcher = mock.patch.object(target, name, stub)
        patcher.start()
        test_case.addCleanup(patcher.stop)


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
