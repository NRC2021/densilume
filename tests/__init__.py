"""Test package for Densilume Studio (stdlib unittest).

Importing it installs ``tests.network_guard``: no test reaches the
network (issue #389).
"""

from tests import network_guard

network_guard.install()
