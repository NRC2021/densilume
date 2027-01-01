"""No test reaches the network (issue #389, ADR-0014 point 10).

The update check is the app's one network request, and tests never send
it: they replace ``studio.update_check.urlopen``. This module is the
backstop for a test that forgets. :func:`install` adds a process-wide
audit hook (PEP 578) that refuses, before anything leaves the machine,
every host-name lookup and every internet (IPv4 or IPv6) connection or
datagram that Python code in the test process starts. The refused call
raises ``ConnectionRefusedError`` (to the update check that is "no
connection", so it fails quietly), the attempt is recorded
(:func:`blocked`) and one line names it on standard error. Local (Unix)
sockets are allowed.

``tests/__init__.py`` installs it, so it covers every run that imports
anything from the ``tests`` package: every test that builds the window
does, through ``tests.startup_support`` or ``tests.gui_harness``, and
``unittest discover`` imports every test module before the first test
runs. An audit hook cannot be removed, which is what a guard wants.
Subprocesses a test starts are outside it.

Not a test module itself.

Issue: https://github.com/NRC2021/densilume/issues/389

Run the tests that check it from the repo root:

    GTK_A11Y=none python3 -m unittest tests.test_update_check -v
"""

import socket
import sys

#: Audit events that look a host name up.
LOOKUP_EVENTS = frozenset(
    {
        "socket.getaddrinfo",
        "socket.gethostbyname",
        "socket.gethostbyaddr",
        "socket.getnameinfo",
    }
)
#: Audit events that send from a socket (``args[0]`` is the socket).
SEND_EVENTS = frozenset({"socket.connect", "socket.sendto", "socket.sendmsg"})
#: The socket families that reach other machines.
INTERNET_FAMILIES = (socket.AF_INET, socket.AF_INET6)

_blocked = []
_installed = False


def _refuse(event, target):
    _blocked.append((event, target))
    message = f"tests never use the network (issue #389): refused {event} {target!r}"
    try:
        print(f"tests/network_guard.py: {message}", file=sys.__stderr__, flush=True)
    except Exception:
        pass
    raise ConnectionRefusedError(message)


def hook(event, args):
    """The audit hook: refuse a lookup or an internet send; allow the rest."""
    if event in LOOKUP_EVENTS:
        target = args[0] if args else None
        if event == "socket.getaddrinfo" and target is None:
            return  # a passive (bind) lookup asks no one
        _refuse(event, target)
    elif event in SEND_EVENTS:
        sock = args[0] if args else None
        if getattr(sock, "family", None) in INTERNET_FAMILIES:
            _refuse(event, args[1] if len(args) > 1 else None)


def install():
    """Install the hook once per process; returns True."""
    global _installed
    if not _installed:
        sys.addaudithook(hook)
        _installed = True
    return _installed


def is_installed():
    """True once :func:`install` has run in this process."""
    return _installed


def blocked():
    """Every refused attempt so far, as ``(event, target)`` pairs."""
    return list(_blocked)
