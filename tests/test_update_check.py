"""Issue #389 — Lumenosity tells you when a new version is available.

ADR-0014 lets the app make one network request: once per start it asks
GitHub for the latest release and, when that release is newer, shows one
toast with a button that opens the release page. These tests pin every
point of the record and every checkbox of the issue. No test ever
contacts GitHub: each replaces ``studio.update_check.urlopen`` (the one
function that sends anything), or replaces ``http.client``'s connection
with one that never opens a socket.

1. ``VersionTests`` (no display) — one leading ``v`` is dropped, missing
   parts count as 0, each part compares as a number (1.10.0 is newer than
   1.9.0), and a tag that doesn't fit is refused.
2. ``CheckServiceTests`` (no display) — a newer release is found and
   named; the same version, an older one, a draft or a pre-release finds
   nothing; no connection, a slow answer, an error answer, a redirect
   elsewhere and an unreadable answer each fail with one line on standard
   error and never raise; the timeout is 10 seconds and at most 1 MiB is
   read; the request holds nothing about the person, their files or the
   scanner; the release page comes from the repository constant and the
   checked tag, never from the answer.
3. ``WireTests`` (no display) — what Python really sends, through
   urllib's own opener and ``http.client`` with a connection that never
   opens a socket: exactly the headers ADR-0014 lists, the 10-second
   timeout, and redirects followed only to ``https://api.github.com/``.
4. ``NoNetworkTests`` (no display) — no module in ``studio/`` but the
   check imports ``urllib.request``, ``http.client`` or ``socket``; the
   test run's network guard refuses every lookup and internet connection.
5. ``SettingTests`` (no display) — ``check_for_updates`` is on by default
   and persists.
6. ``ToastKitTests`` (GUI) — the shared toast can have a button and stay
   until it is closed; links open through the desktop's launcher.
7. ``WindowUpdateTests`` (GUI) — the toast and its button in the real
   window; nothing for an older version or a failure; with the setting
   off nothing is requested; turning it off mid-check drops the answer;
   startup never waits for the check; the toast waits for the loading
   screen; the menu item is ticked by the setting and writes it; a test
   that sends the request fails.
8. ``AppStartTests`` (GUI) — the app checks once per start: opening more
   files into the running app never checks again.

Issue: https://github.com/NRC2021/densilume/issues/389

Run from the repo root:

    GTK_A11Y=none python3 -m unittest tests.test_update_check -v
"""

import ast
import contextlib
import getpass
import http.client
import io
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None

try:
    import gi

    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    from gi.repository import Adw, Gtk  # noqa: F401

    GTK_AVAILABLE = True
except (ImportError, ValueError):  # pragma: no cover - env dependent
    GTK_AVAILABLE = False

API = "https://api.github.com/repos/NRC2021/densilume/releases/latest"
PAGE = "https://github.com/NRC2021/densilume/releases/tag/{tag}"
MIB = 1024 * 1024


def load():
    """``studio.update_check``, imported inside each test so each fails alone."""
    from studio import update_check

    return update_check


def release(tag, draft=False, prerelease=False, **extra):
    """GitHub's answer for a release (only the fields the check may read, plus ``extra``)."""
    answer = {"tag_name": tag, "draft": draft, "prerelease": prerelease}
    answer.update(extra)
    return answer


class FakeResponse:
    """GitHub's answer, handed out in reads of at most 64 KiB.

    Records each amount asked for; an unbounded read fails the test.
    """

    def __init__(self, body, read_error=None):
        self.body = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.read_error = read_error
        self.delivered = 0
        self.asked = []
        self.closed = False

    def read(self, amount=-1):
        self.asked.append(amount)
        if amount is None or amount < 0:
            raise AssertionError("the answer was read with no limit")
        if self.read_error is not None:
            raise self.read_error
        chunk = self.body[self.delivered : self.delivered + min(amount, 64 * 1024)]
        self.delivered += len(chunk)
        return chunk

    def close(self):
        self.closed = True


class FakeOpener:
    """Stands in for ``update_check.urlopen``; records every call."""

    def __init__(self, answer=None, error=None):
        self.answer = answer
        self.error = error
        self.calls = []
        self.threads = []
        self.responses = []

    def __call__(self, request, timeout):
        self.calls.append((request, timeout))
        self.threads.append(threading.current_thread())
        if self.error is not None:
            raise self.error
        response = self.answer if isinstance(self.answer, FakeResponse) else FakeResponse(self.answer)
        self.responses.append(response)
        return response


class BlockingOpener(FakeOpener):
    """A ``FakeOpener`` that waits for ``release`` before it answers."""

    def __init__(self, answer=None, error=None):
        super().__init__(answer, error)
        self.started = threading.Event()
        self.release = threading.Event()

    def __call__(self, request, timeout):
        self.started.set()
        self.release.wait(10)
        return super().__call__(request, timeout)


def run_check(test_case, opener, current="1.1.2"):
    """Run the check with ``opener``; returns (result, stderr lines)."""
    update_check = load()
    errors = io.StringIO()
    with mock.patch.object(update_check, "urlopen", opener), contextlib.redirect_stderr(errors):
        result = update_check.check_for_update(current)
    return result, errors.getvalue().splitlines()


# --- 1. versions --------------------------------------------------------------


class VersionTests(unittest.TestCase):
    """ADR-0014 point 7: how versions are compared."""

    def test_1_10_0_is_newer_than_1_9_0(self):
        update_check = load()
        newer = update_check.is_newer
        parse = update_check.parse_version
        self.assertTrue(newer(parse("1.10.0"), parse("1.9.0")))
        self.assertFalse(newer(parse("1.9.0"), parse("1.10.0")))
        self.assertTrue(newer(parse("2.0"), parse("1.99.99")))
        self.assertTrue(newer(parse("1.2.0.1"), parse("1.2")))

    def test_one_leading_v_is_dropped_and_missing_parts_count_as_zero(self):
        update_check = load()
        parse = update_check.parse_version
        self.assertEqual(parse("v1.2"), (1, 2))
        self.assertEqual(parse("v0.0.1"), (0, 0, 1))
        self.assertEqual(parse("1.1.2"), (1, 1, 2))
        for left, right in (("1.2", "1.2.0"), ("v1.2", "1.2.0.0"), ("1", "1.0.0")):
            with self.subTest(left=left, right=right):
                self.assertFalse(update_check.is_newer(parse(left), parse(right)))
                self.assertFalse(update_check.is_newer(parse(right), parse(left)))

    def test_a_tag_that_does_not_fit_is_refused(self):
        parse = load().parse_version
        for tag in (
            "1.2.0-rc1", "", "v", "vv1.2", "V1.2", "1..2", ".1", "1.", " 1.2", "1.2 ",
            "1.2\n", "release-1", "1.2.x", "+1.2", "-1.2", "١.٢", "²", "1" * 5000,
            None, 12, 1.2, ["1.2"],
        ):
            with self.subTest(tag=tag if not isinstance(tag, str) or len(tag) < 20 else "long"):
                self.assertIsNone(parse(tag))


# --- 2. the check --------------------------------------------------------------


class CheckServiceTests(unittest.TestCase):
    """ADR-0014 points 2, 4, 6, 7, 8 and 9, with ``urlopen`` replaced."""

    def test_a_newer_release_is_found_and_named(self):
        update_check = load()
        opener = FakeOpener(release("1.2.0"))
        result, errors = run_check(self, opener)
        self.assertTrue(result.is_newer)
        self.assertEqual(result.outcome, update_check.NEWER)
        self.assertEqual(result.version, "1.2.0")
        self.assertEqual(result.release_page_url, PAGE.format(tag="1.2.0"))
        self.assertEqual(errors, [])
        self.assertEqual(len(opener.calls), 1)
        self.assertTrue(opener.responses[0].closed)

    def test_the_same_or_an_older_version_finds_nothing(self):
        update_check = load()
        for tag in ("1.1.2", "v1.1.2", "1.1.2.0", "1.1.1", "1.0", "v0.0.1", "0.99.99"):
            with self.subTest(tag=tag):
                result, errors = run_check(self, FakeOpener(release(tag)))
                self.assertFalse(result.is_newer)
                self.assertEqual(result.outcome, update_check.NOT_NEWER)
                self.assertIsNone(result.release_page_url)
                self.assertEqual(errors, [])

    def test_a_draft_or_a_prerelease_finds_nothing(self):
        update_check = load()
        for answer in (
            release("9.0.0", draft=True),
            release("9.0.0", prerelease=True),
            release("9.0.0-rc1", prerelease=True),
        ):
            with self.subTest(answer=answer):
                result, errors = run_check(self, FakeOpener(answer))
                self.assertFalse(result.is_newer)
                self.assertEqual(result.outcome, update_check.IGNORED)
                self.assertEqual(errors, [], "a draft or pre-release is ignored, not a failure")

    def test_1_10_0_counts_as_newer_than_1_9_0(self):
        result, _errors = run_check(self, FakeOpener(release("1.10.0")), current="1.9.0")
        self.assertTrue(result.is_newer)
        result, _errors = run_check(self, FakeOpener(release("1.9.0")), current="1.10.0")
        self.assertFalse(result.is_newer)

    def test_a_v_tag_is_named_without_its_v_and_its_page_keeps_it(self):
        result, _errors = run_check(self, FakeOpener(release("v1.2.0")))
        self.assertTrue(result.is_newer)
        self.assertEqual(result.version, "1.2.0")
        self.assertEqual(result.release_page_url, PAGE.format(tag="v1.2.0"))
        result, _errors = run_check(self, FakeOpener(release("1.2")), current="1.2.0")
        self.assertFalse(result.is_newer)

    def test_a_tag_that_does_not_fit_fails_with_one_line(self):
        update_check = load()
        for tag in ("1.2.0-rc1", "", "vv1.2", "1..2", "١.٢", "1" * 5000, None, 120):
            with self.subTest(tag=tag if not isinstance(tag, str) or len(tag) < 20 else "long"):
                answer = release(tag)
                if tag is None:
                    del answer["tag_name"]
                result, errors = run_check(self, FakeOpener(answer))
                self.assertFalse(result.is_newer)
                self.assertEqual(result.outcome, update_check.FAILED)
                self.assertEqual(len(errors), 1, errors)
                self.assertTrue(errors[0].startswith("Update check failed: "), errors[0])
                self.assertLess(len(errors[0]), 400)

    def test_no_connection_a_slow_answer_or_an_error_answer_fails_quietly(self):
        update_check = load()
        cases = {
            "no connection": urllib.error.URLError(ConnectionRefusedError(111, "Connection refused")),
            "no address": urllib.error.URLError(socket.gaierror(-3, "Temporary failure")),
            "slow to connect": urllib.error.URLError(TimeoutError("timed out")),
            "slow to answer": TimeoutError("The read operation timed out"),
            "hourly limit": urllib.error.HTTPError(API, 403, "rate limit exceeded", {}, None),
            "too many requests": urllib.error.HTTPError(API, 429, "Too Many Requests", {}, None),
            "not found": urllib.error.HTTPError(API, 404, "Not Found", {}, None),
            "server error": urllib.error.HTTPError(API, 500, "Internal Server Error", {}, None),
            "reset": ConnectionResetError(104, "Connection reset by peer"),
            "cut short": http.client.IncompleteRead(b"{"),
            "a bug": ValueError("unexpected"),
        }
        for name, error in cases.items():
            with self.subTest(name):
                result, errors = run_check(self, FakeOpener(error=error))
                self.assertFalse(result.is_newer)
                self.assertEqual(result.outcome, update_check.FAILED)
                self.assertEqual(len(errors), 1, errors)
                self.assertTrue(errors[0].startswith("Update check failed: "))
        result, errors = run_check(
            self, FakeOpener(FakeResponse(release("9.0.0"), read_error=TimeoutError("timed out")))
        )
        self.assertEqual(result.outcome, update_check.FAILED)
        self.assertIn("within 10 seconds", errors[0])
        self.assertEqual(len(errors), 1)

    def test_an_unreadable_answer_fails_quietly(self):
        update_check = load()
        for body in (
            b"", b"not json", b"\xff\xfe\x00garbage", b"[" * 200000, b"[]", b'"1.2.0"', b"null",
            b'{"tag_name": 1' + b"0" * 5000 + b"}",
        ):
            with self.subTest(body=body[:20]):
                result, errors = run_check(self, FakeOpener(FakeResponse(body)))
                self.assertFalse(result.is_newer)
                self.assertEqual(result.outcome, update_check.FAILED)
                self.assertEqual(len(errors), 1, errors)

    def test_the_timeout_is_ten_seconds(self):
        update_check = load()
        opener = FakeOpener(release("1.0.0"))
        run_check(self, opener)
        self.assertEqual(update_check.TIMEOUT_SECONDS, 10)
        self.assertEqual(opener.calls[0][1], 10)

    def test_at_most_one_mebibyte_is_read(self):
        update_check = load()
        self.assertEqual(update_check.MAX_ANSWER_BYTES, MIB)
        too_big = FakeResponse(release("9.9.9", body="x" * (3 * MIB)))
        result, errors = run_check(self, FakeOpener(too_big))
        self.assertLessEqual(too_big.delivered, MIB)
        self.assertTrue(all(0 < amount <= MIB for amount in too_big.asked), too_big.asked)
        self.assertEqual(result.outcome, update_check.FAILED)
        self.assertEqual(len(errors), 1)

        # An answer of exactly 1 MiB is read whole.
        base = json.dumps(release("1.2.0", body=""))
        exact = json.dumps(release("1.2.0", body="x" * (MIB - len(base)))).encode()
        self.assertEqual(len(exact), MIB)
        result, errors = run_check(self, FakeOpener(FakeResponse(exact)))
        self.assertTrue(result.is_newer)
        self.assertEqual(errors, [])

    def test_the_request_holds_no_user_file_or_scanner_information(self):
        opener = FakeOpener(release("1.0.0"))
        run_check(self, opener)
        request, _timeout = opener.calls[0]
        self.assertEqual(request.full_url, API)
        self.assertEqual(request.get_method(), "GET")
        self.assertIsNone(request.data)
        self.assertEqual(
            dict(request.header_items()),
            {"User-agent": "Lumenosity", "Accept": "application/vnd.github+json"},
        )
        self.assertEqual(request.unredirected_hdrs, {})
        sent = " ".join([request.full_url] + [f"{k}: {v}" for k, v in request.header_items()])
        for private in (
            str(Path.home()), getpass.getuser(), socket.gethostname(), "1.1.2",
            "settings.json", ".tif", "scanimage", "epkowa", "V550",
        ):
            if len(private) >= 3:
                with self.subTest(private=private):
                    self.assertNotIn(private, sent)

    def test_the_release_page_comes_from_the_constant_and_the_tag_never_the_answer(self):
        update_check = load()
        answer = release(
            "1.2.0",
            html_url="https://evil.example/phish",
            url="https://evil.example/api",
            tarball_url="https://evil.example/t.tgz",
        )
        result, _errors = run_check(self, FakeOpener(answer))
        self.assertEqual(result.release_page_url, PAGE.format(tag="1.2.0"))
        with mock.patch.object(update_check, "REPOSITORY", "someone/renamed"):
            self.assertEqual(
                result.release_page_url,
                "https://github.com/someone/renamed/releases/tag/1.2.0",
            )

    def test_the_repository_and_the_app_name_are_each_typed_once(self):
        update_check = load()
        self.assertEqual(update_check.REPOSITORY, "NRC2021/densilume")
        self.assertEqual(
            update_check.LATEST_RELEASE_URL,
            f"https://api.github.com/repos/{update_check.REPOSITORY}/releases/latest",
        )
        self.assertEqual(update_check.HEADERS["User-Agent"], update_check.APP_NAME)
        source = (REPO_ROOT / "studio" / "update_check.py").read_text()
        tree = ast.parse(source)
        docstrings = {
            id(node.value)
            for node in ast.walk(tree)
            if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)
        }
        strings = [
            node.value
            for node in ast.walk(tree)
            if isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and id(node) not in docstrings
        ]
        self.assertEqual(sum("NRC2021/densilume" in text for text in strings), 1)
        self.assertEqual(strings.count(update_check.APP_NAME), 1)

    def test_the_app_version_comes_from_the_one_place(self):
        update_check = load()
        from studio import version

        update_check_opener = FakeOpener(release("1.2.0"))
        errors = io.StringIO()
        with mock.patch.object(update_check, "urlopen", update_check_opener), \
                mock.patch.object(version, "VERSION", "2.0.0"), \
                contextlib.redirect_stderr(errors):
            result = update_check.check_for_update()
        self.assertFalse(result.is_newer)
        with mock.patch.object(update_check, "urlopen", FakeOpener(release("1.2.0"))), \
                mock.patch.object(version, "VERSION", "1.1.9"):
            self.assertTrue(update_check.check_for_update().is_newer)

    def test_the_check_imports_no_gtk(self):
        load()
        code = (
            "import sys; import studio.update_check; "
            "sys.exit(1 if 'gi' in sys.modules else 0)"
        )
        result = subprocess.run(
            [sys.executable, "-c", code], cwd=str(REPO_ROOT), capture_output=True, timeout=60
        )
        self.assertEqual(result.returncode, 0, result.stderr)


# --- 3. on the wire --------------------------------------------------------------


class WireSocket:
    """What ``http.client`` writes is kept; what it reads is ``answer``."""

    def __init__(self, sent, answer):
        self.sent = sent
        self.answer = answer

    def sendall(self, data):
        self.sent.extend(data)

    def makefile(self, mode, *args, **kwargs):
        return io.BytesIO(self.answer)

    def close(self):
        pass


class WireConnection(http.client.HTTPSConnection):
    """An HTTPS connection that never opens a socket.

    Each connection takes the next answer from ``answers`` and logs its
    host, port, timeout and every byte Python sends into ``log``.
    """

    answers = []
    log = []

    def __init__(
        self, host, port=None, *, timeout=None, source_address=None, context=None, blocksize=8192
    ):
        # HTTPSConnection.__init__ finds its parent class through the name
        # http.client.HTTPSConnection, which the tests point at this class.
        http.client.HTTPConnection.__init__(
            self, host, port, timeout, source_address, blocksize=blocksize
        )
        self.context = context  # urllib's certificate-checking context, kept

    def connect(self):
        entry = {"host": self.host, "port": self.port, "timeout": self.timeout, "sent": bytearray()}
        WireConnection.log.append(entry)
        self.sock = WireSocket(entry["sent"], WireConnection.answers.pop(0))


def http_answer(status, reason, body=b"", headers=()):
    body = body if isinstance(body, bytes) else json.dumps(body).encode()
    lines = [f"HTTP/1.1 {status} {reason}", f"Content-Length: {len(body)}", "Connection: close"]
    lines += [f"{name}: {value}" for name, value in headers]
    return ("\r\n".join(lines) + "\r\n\r\n").encode() + body


def sent_request(entry):
    """(request line, {header: value}, number of header lines, body) of one sent request."""
    head, _sep, body = bytes(entry["sent"]).partition(b"\r\n\r\n")
    lines = head.decode("latin-1").split("\r\n")
    headers = dict(line.split(": ", 1) for line in lines[1:])
    return lines[0], headers, len(lines) - 1, body


class WireTests(unittest.TestCase):
    """ADR-0014 points 2, 4 and 9 on the wire: the real opener, no socket."""

    def setUp(self):
        self.update_check = load()
        WireConnection.answers = []
        WireConnection.log = []
        for target, name, value in (
            (http.client, "HTTPSConnection", WireConnection),
            (urllib.request, "getproxies", dict),  # no proxy from the environment
        ):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def check(self, *answers):
        WireConnection.answers = list(answers)
        errors = io.StringIO()
        with contextlib.redirect_stderr(errors):
            result = self.update_check.check_for_update("1.1.2")
        return result, errors.getvalue().splitlines()

    EXPECTED_HEADERS = {
        "Host": "api.github.com",
        "Accept-Encoding": "identity",
        "User-Agent": "Lumenosity",
        "Accept": "application/vnd.github+json",
        "Connection": "close",
    }

    def test_exactly_the_listed_headers_are_sent(self):
        result, errors = self.check(http_answer(200, "OK", release("1.2.0")))
        self.assertTrue(result.is_newer)
        self.assertEqual(errors, [])
        self.assertEqual(len(WireConnection.log), 1)
        entry = WireConnection.log[0]
        self.assertEqual((entry["host"], entry["port"]), ("api.github.com", 443))
        request_line, headers, count, body = sent_request(entry)
        self.assertEqual(request_line, "GET /repos/NRC2021/densilume/releases/latest HTTP/1.1")
        self.assertEqual(headers, self.EXPECTED_HEADERS)
        self.assertEqual(count, len(self.EXPECTED_HEADERS), "a header was sent twice")
        self.assertEqual(body, b"")
        self.assertNotIn(b"Python-urllib", bytes(entry["sent"]))
        self.assertNotIn(b"1.1.2", bytes(entry["sent"]))
        self.assertNotIn(b"Cookie", bytes(entry["sent"]))
        self.assertNotIn(b"Authorization", bytes(entry["sent"]))

    def test_the_connection_waits_ten_seconds(self):
        self.check(http_answer(200, "OK", release("1.0.0")))
        self.assertEqual(WireConnection.log[0]["timeout"], 10)

    def test_a_redirect_to_another_api_address_is_followed_with_the_same_headers(self):
        moved = "https://api.github.com/repositories/42/releases/latest"
        result, errors = self.check(
            http_answer(301, "Moved Permanently", headers=[("Location", moved)]),
            http_answer(200, "OK", release("1.2.0")),
        )
        self.assertTrue(result.is_newer)
        self.assertEqual(errors, [])
        self.assertEqual(len(WireConnection.log), 2)
        request_line, headers, count, _body = sent_request(WireConnection.log[1])
        self.assertEqual(request_line, "GET /repositories/42/releases/latest HTTP/1.1")
        self.assertEqual(headers, self.EXPECTED_HEADERS)
        self.assertEqual(count, len(self.EXPECTED_HEADERS))

    def test_a_redirect_anywhere_else_is_a_failure(self):
        update_check = self.update_check
        for target in (
            "https://github.com/NRC2021/densilume/releases/latest",
            "http://api.github.com/repos/NRC2021/densilume/releases/latest",
            "https://api.github.com.evil.example/releases/latest",
            "https://user@api.github.com/releases/latest",
            "https://api.github.com:8443/releases/latest",
            "ftp://api.github.com/releases/latest",
        ):
            with self.subTest(target=target):
                WireConnection.log = []
                result, errors = self.check(
                    http_answer(302, "Found", headers=[("Location", target)]),
                    http_answer(200, "OK", release("9.0.0")),
                )
                self.assertFalse(result.is_newer)
                self.assertEqual(result.outcome, update_check.FAILED)
                self.assertEqual(len(errors), 1, errors)
                self.assertEqual(len(WireConnection.log), 1, "the redirect was followed")

    def test_an_error_answer_on_the_wire_fails_with_one_line(self):
        update_check = self.update_check
        result, errors = self.check(
            http_answer(403, "rate limit exceeded", {"message": "API rate limit exceeded"})
        )
        self.assertEqual(result.outcome, update_check.FAILED)
        self.assertEqual(errors, ["Update check failed: GitHub answered 403 rate limit exceeded"])

    def test_only_api_github_com_over_https_counts_as_an_api_address(self):
        is_api = self.update_check.is_api_address
        self.assertTrue(is_api("https://api.github.com/repos/x/y/releases/latest"))
        self.assertTrue(is_api("https://API.github.com/repositories/1"))
        for url in (
            "http://api.github.com/", "https://github.com/", "https://api.github.com.evil/",
            "https://evil.example/api.github.com/", "https://a:b@api.github.com/",
            "https://api.github.com:99999/", "file:///etc/passwd", "",
        ):
            with self.subTest(url=url):
                self.assertFalse(is_api(url))


# --- 4. no network anywhere else -------------------------------------------------

NETWORK_MODULES = ("urllib.request", "http.client", "socket")


def network_imports(source):
    """The network modules ``source`` imports, by every import form."""
    found = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            names = [node.module] + [f"{node.module}.{alias.name}" for alias in node.names]
        else:
            continue
        for name in names:
            for module in NETWORK_MODULES:
                if name == module or name.startswith(module + "."):
                    found.add(module)
    return found


class NoNetworkTests(unittest.TestCase):
    """ADR-0014 points 1 and 10: one exception, and tests never go online."""

    def test_only_the_update_check_imports_a_network_module(self):
        # The scan sees every import form ...
        fixture = (
            "import socket\n"
            "import urllib.request as r\n"
            "from urllib import request\n"
            "from urllib.request import urlopen\n"
            "from http import client\n"
            "import http.client\n"
            "from socket import create_connection\n"
            "import urllib.parse, json\n"
        )
        self.assertEqual(network_imports(fixture), set(NETWORK_MODULES))
        self.assertEqual(network_imports("import urllib.parse\nimport json\n"), set())
        # ... and only the update check uses one.
        importers = {}
        for path in sorted((REPO_ROOT / "studio").rglob("*.py")):
            found = network_imports(path.read_text())
            if found:
                importers[str(path.relative_to(REPO_ROOT))] = sorted(found)
        self.assertEqual(importers, {"studio/update_check.py": ["urllib.request"]})

    def test_the_test_run_refuses_the_checks_lookup_and_any_internet_connection(self):
        from tests import network_guard

        update_check = load()
        self.assertTrue(network_guard.is_installed(), "tests/__init__.py installs the guard")
        before = len(network_guard.blocked())
        named = io.StringIO()
        patcher = mock.patch.object(sys, "__stderr__", named)
        patcher.start()
        self.addCleanup(patcher.stop)
        # sys.audit raises the events a real lookup and a real connection
        # raise, to every installed hook, without touching the network:
        # first the lookup the update check's own request starts with.
        with self.assertRaises(ConnectionRefusedError):
            sys.audit("socket.getaddrinfo", update_check.API_HOST, 443, 0, 0, 0)
        expected = ["socket.getaddrinfo"]
        for family, address in (
            (socket.AF_INET, ("140.82.112.6", 443)),
            (socket.AF_INET6, ("2606:50c0:8000::154", 443, 0, 0)),
        ):
            try:
                sock = socket.socket(family, socket.SOCK_STREAM)  # not connected
            except OSError:
                continue  # no IPv6 here
            with self.subTest(family=family), sock:
                with self.assertRaises(ConnectionRefusedError):
                    sys.audit("socket.connect", sock, address)
                expected.append("socket.connect")
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as local:
            sys.audit("socket.connect", local, "/tmp/not-a-network")  # allowed
        sys.audit("socket.getaddrinfo", None, 0, 0, 0, 0)  # a passive lookup asks no one
        blocked = network_guard.blocked()[before:]
        self.assertEqual([event for event, _target in blocked], expected)
        lines = named.getvalue().splitlines()
        self.assertEqual(len(lines), len(expected), "one line names each refusal")
        self.assertIn("refused socket.getaddrinfo 'api.github.com'", lines[0])


# --- 5. the setting ------------------------------------------------------------------


class SettingTests(unittest.TestCase):
    """ADR-0014 point 5: ``check_for_updates``, on by default."""

    def test_the_setting_is_on_by_default_and_persists(self):
        from studio.settings import DEFAULTS, Settings

        self.assertIs(DEFAULTS["check_for_updates"], True)
        self.assertEqual(load().SETTING, "check_for_updates")
        folder = Path(tempfile.mkdtemp(prefix="pn-update-setting-", dir=_SCRATCH_BASE))
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        path = folder / "settings.json"
        self.assertIs(Settings(path=path).get("check_for_updates"), True)
        Settings(path=path).set("check_for_updates", False)
        self.assertIs(Settings(path=path).get("check_for_updates"), False)
        path.write_text(json.dumps({"check_for_updates": "no"}))
        self.assertIs(Settings(path=path).get("check_for_updates"), True)


# --- GUI ----------------------------------------------------------------------------------


def require_display():
    from gi.repository import Gtk

    if not Gtk.init_check():
        raise unittest.SkipTest("no display available for GUI tests")
    try:
        Gtk.Window()  # canary: some setups pass init_check but fail here
    except RuntimeError as exc:
        raise unittest.SkipTest(f"display unusable: {exc}")


class FakeLauncher:
    """Stands in for ``Gtk.UriLauncher``: no browser ever opens."""

    made = []

    def __init__(self, uri):
        self.uri = uri
        self.launches = []
        self.finish_error = None

    @classmethod
    def new(cls, uri):
        launcher = cls(uri)
        cls.made.append(launcher)
        return launcher

    def launch(self, parent, cancellable, callback):
        self.launches.append(parent)
        self.callback = callback

    def launch_finish(self, result):
        if self.finish_error is not None:
            raise self.finish_error
        return True


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class ToastKitTests(unittest.TestCase):
    """ADR-0014 point 8: the button lives in the kit's one toast place."""

    @classmethod
    def setUpClass(cls):
        require_display()

    def setUp(self):
        from studio.ui import kit

        self.kit = kit
        FakeLauncher.made = []

    def test_a_toast_can_have_a_button_and_stay_until_closed(self):
        clicks = []
        toast = self.kit.make_toast(
            "Version 1.2.0 is available",
            button_label="Open Release Page",
            on_button=lambda: clicks.append(1),
            timeout=self.kit.TOAST_STAYS,
        )
        self.assertEqual(self.kit.TOAST_STAYS, 0)
        self.assertEqual(toast.get_title(), "Version 1.2.0 is available")
        self.assertFalse(toast.get_use_markup())
        self.assertEqual(toast.get_timeout(), 0)
        self.assertEqual(toast.get_button_label(), "Open Release Page")
        toast.emit("button-clicked")
        self.assertEqual(clicks, [1])
        plain = self.kit.make_toast("Saved")
        self.assertEqual(plain.get_timeout(), self.kit.TOAST_TIMEOUT_SECONDS)
        self.assertIsNone(plain.get_button_label())

    def test_show_toast_hands_the_button_to_the_host_and_plain_toasts_as_before(self):
        from gi.repository import Gtk

        calls = []
        host = Gtk.Box()
        host.show_toast = lambda *args, **kwargs: calls.append((args, kwargs))
        child = Gtk.Label()
        host.append(child)
        callback = object()
        self.kit.show_toast(child, "Saved")
        self.kit.show_toast(
            child, "Version 1.2.0 is available", button_label="Open Release Page",
            on_button=callback, timeout=self.kit.TOAST_STAYS,
        )
        self.assertEqual(calls[0], (("Saved",), {}))  # one-argument hosts still work
        self.assertEqual(
            calls[1],
            (
                ("Version 1.2.0 is available",),
                {"button_label": "Open Release Page", "on_button": callback, "timeout": 0},
            ),
        )
        from tests import gui_harness as harness

        recorded = harness.collect_toasts(host)
        self.kit.show_toast(child, "A", button_label="B", timeout=0)
        self.assertEqual(recorded, ["A"])

    def test_a_link_opens_through_the_desktop_launcher(self):
        from gi.repository import GLib, Gtk

        widget = Gtk.Label()
        errors = io.StringIO()
        with mock.patch.object(Gtk, "UriLauncher", FakeLauncher):
            self.kit.open_uri(widget, "https://github.com/NRC2021/densilume/releases/tag/1.2.0")
            launcher = FakeLauncher.made[0]
            self.assertEqual(launcher.uri, "https://github.com/NRC2021/densilume/releases/tag/1.2.0")
            self.assertEqual(launcher.launches, [None])
            launcher.finish_error = GLib.Error("no browser")
            with contextlib.redirect_stderr(errors):
                launcher.callback(launcher, None)
        self.assertEqual(len(errors.getvalue().splitlines()), 1)
        self.assertIn("no browser", errors.getvalue())


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class WindowUpdateTests(unittest.TestCase):
    """ADR-0014 points 3, 5 and 8 in the real window (never presented)."""

    @classmethod
    def setUpClass(cls):
        require_display()

    def setUp(self):
        from gi.repository import Adw, Gtk

        import studio.ui.convert_page as convert_module
        import studio.ui.queue_page as queue_module
        from studio.settings import Settings
        from studio.ui.window import StudioWindow
        from tests import gui_harness as harness
        from tests.startup_support import stub_startup_probes, wait_for_startup

        self.update_check = load()
        self.harness = harness
        self.Settings = Settings
        self.StudioWindow = StudioWindow
        self.wait_for_startup = wait_for_startup
        self.tmp = Path(tempfile.mkdtemp(prefix="pn-update-window-", dir=_SCRATCH_BASE)).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.settings_path = self.tmp / "settings.json"

        for module in (convert_module, queue_module):
            patcher = mock.patch.object(module, "get_all_adapters", list)
            patcher.start()
            self.addCleanup(patcher.stop)
        stub_startup_probes(self)

        self.toasts = []
        real_add_toast = Adw.ToastOverlay.add_toast

        def spy(overlay, toast):
            self.toasts.append(toast)
            return real_add_toast(overlay, toast)

        FakeLauncher.made = []
        for target, name, value in (
            (Adw.ToastOverlay, "add_toast", spy),
            (Gtk, "UriLauncher", FakeLauncher),
        ):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def use_opener(self, opener):
        patcher = mock.patch.object(self.update_check, "urlopen", opener)
        patcher.start()
        self.addCleanup(patcher.stop)
        if isinstance(opener, BlockingOpener):
            self.addCleanup(opener.release.set)
        return opener

    def make_window(self, check_for_updates=None, wait=True):
        settings = self.Settings(path=self.settings_path)
        if check_for_updates is not None:
            settings.set("check_for_updates", check_for_updates)
        window = self.StudioWindow(settings=settings)
        self.addCleanup(window.destroy)
        if wait:
            self.assertTrue(self.wait_for_startup(window), "startup never finished")
        return window

    def finish(self, thread):
        """Let the check's thread end and its answer reach the window."""
        thread.join(10)
        self.assertFalse(thread.is_alive())
        self.harness.wait_idle()

    def update_threads(self):
        from studio.ui import window as window_module

        return {t for t in threading.enumerate() if t.name == window_module.UPDATE_THREAD_NAME}

    def toast_titles(self):
        return [toast.get_title() for toast in self.toasts]

    def menu_item(self, window, label):
        """Open the main menu as a person would; return its item ``label``."""
        harness = self.harness
        menu = harness.find(window, "button", "Main menu")
        harness.click(menu)
        harness.wait_idle()
        items = [
            widget
            for role in ("menu-item", "menu-item-checkbox")
            for widget in harness.find_all(menu, role, reachable=True)
            if label in harness.visible_texts(widget)
        ]
        self.assertEqual(len(items), 1, f"menu items named {label!r}")
        return items[0]

    # -- the toast ---------------------------------------------------------

    def test_a_newer_release_shows_one_toast_whose_button_opens_its_page(self):
        opener = self.use_opener(
            FakeOpener(release("1.2.0", html_url="https://evil.example/phish"))
        )
        window = self.make_window()
        self.finish(window.start_update_check())
        self.assertEqual(len(opener.calls), 1)
        self.assertEqual(self.toast_titles(), ["Version 1.2.0 is available"])
        toast = self.toasts[0]
        self.assertEqual(toast.get_timeout(), 0, "the toast stays until it is closed")
        self.assertEqual(toast.get_button_label(), "Open Release Page")

        button = self.harness.find(window, "button", "Open Release Page")
        self.harness.click(button)
        self.assertEqual(
            [launcher.uri for launcher in FakeLauncher.made],
            ["https://github.com/NRC2021/densilume/releases/tag/1.2.0"],
        )
        self.assertEqual(FakeLauncher.made[0].launches, [window])

    def test_the_same_version_a_draft_or_no_answer_shows_nothing(self):
        cases = {
            "same": FakeOpener(release("1.1.2")),
            "older": FakeOpener(release("1.0.0")),
            "draft": FakeOpener(release("9.0.0", draft=True)),
            "offline": FakeOpener(error=urllib.error.URLError(OSError(101, "Network is unreachable"))),
        }
        for name, opener in cases.items():
            with self.subTest(name):
                self.toasts.clear()
                self.use_opener(opener)
                window = self.make_window()
                with contextlib.redirect_stderr(io.StringIO()):
                    self.finish(window.start_update_check())
                self.assertEqual(len(opener.calls), 1)
                self.assertEqual(self.toasts, [])

    # -- the setting ---------------------------------------------------------

    def test_with_the_setting_off_nothing_is_requested(self):
        opener = self.use_opener(FakeOpener(release("9.0.0")))
        before = self.update_threads()
        window = self.make_window(check_for_updates=False)
        self.assertIsNone(window.start_update_check())
        self.harness.wait_idle()
        self.assertEqual(opener.calls, [])
        self.assertEqual(self.update_threads() - before, set())
        self.assertEqual(self.toasts, [])

    def test_turning_the_setting_off_mid_check_ignores_the_answer(self):
        opener = self.use_opener(BlockingOpener(release("9.0.0")))
        window = self.make_window()
        thread = window.start_update_check()
        self.assertTrue(opener.started.wait(5))
        window.activate_action(f"win.{self.update_action()}", None)  # off
        self.assertIs(self.Settings(path=self.settings_path).get("check_for_updates"), False)
        window.activate_action(f"win.{self.update_action()}", None)  # and on again
        self.assertIs(self.Settings(path=self.settings_path).get("check_for_updates"), True)
        opener.release.set()
        self.finish(thread)
        self.assertEqual(len(opener.calls), 1)
        self.assertEqual(self.toasts, [])

    def update_action(self):
        from studio.ui import window as window_module

        return window_module.UPDATE_ACTION

    def test_the_menu_item_is_ticked_by_the_setting_and_writes_it(self):
        self.use_opener(FakeOpener(release("1.0.0")))
        window = self.make_window(wait=False)
        # The item stays usable while the loading screen is up.
        self.assertTrue(window.is_starting_up())
        self.assertTrue(window.lookup_action(self.update_action()).get_enabled())
        self.assertTrue(self.wait_for_startup(window))

        item = self.menu_item(window, "Check for New Versions at Startup")
        self.assertTrue(item.get_property("active"), "on by default")
        self.assertTrue(self.harness.is_usable(item))
        item.emit("clicked")
        self.harness.wait_idle()
        self.assertIs(self.Settings(path=self.settings_path).get("check_for_updates"), False)

        item = self.menu_item(window, "Check for New Versions at Startup")
        self.assertFalse(item.get_property("active"))
        # A window built on the saved setting shows it unticked.
        second = self.make_window()
        self.assertFalse(
            self.menu_item(second, "Check for New Versions at Startup").get_property("active")
        )

    # -- when it runs --------------------------------------------------------

    def test_the_window_finishes_startup_while_the_check_is_still_blocked(self):
        opener = self.use_opener(BlockingOpener(release("1.2.0")))
        window = self.make_window(wait=False)
        started = time.monotonic()
        thread = window.start_update_check()
        self.assertLess(time.monotonic() - started, 1.0, "starting the check waited")
        self.assertTrue(opener.started.wait(5))
        self.assertTrue(self.wait_for_startup(window), "startup waited for the check")
        self.assertTrue(thread.is_alive())
        self.assertFalse(opener.release.is_set())
        self.assertEqual(self.toasts, [])
        opener.release.set()
        self.finish(thread)
        self.assertEqual(self.toast_titles(), ["Version 1.2.0 is available"])

    def test_a_newer_release_found_during_startup_waits_for_the_loading_screen(self):
        import studio.ui.scan_page as scan_module

        gate = threading.Event()
        self.addCleanup(gate.set)

        def slow_scanner_probe(timeout=30):
            gate.wait(10)
            return []

        patcher = mock.patch.object(scan_module, "list_scanners", slow_scanner_probe)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.use_opener(FakeOpener(release("1.2.0")))
        window = self.make_window(wait=False)
        self.finish(window.start_update_check())
        self.assertTrue(window.is_starting_up())
        self.assertEqual(self.toasts, [], "shown over the loading screen")
        gate.set()
        self.assertTrue(self.wait_for_startup(window))
        self.harness.wait_idle()
        self.assertEqual(self.toast_titles(), ["Version 1.2.0 is available"])

    def test_the_check_runs_once_on_its_own_daemon_thread(self):
        opener = self.use_opener(FakeOpener(release("1.0.0")))
        window = self.make_window()
        thread = window.start_update_check()
        self.finish(thread)
        self.assertTrue(thread.daemon, "a daemon thread never holds up quitting")
        self.assertIs(opener.threads[0], thread)
        self.assertIsNot(thread, threading.main_thread())
        self.assertIsNone(window.start_update_check(), "a second start checked again")
        tiff = self.tmp / "more.tiff"
        from PIL import Image

        Image.new("RGB", (8, 6), (10, 20, 30)).save(tiff, format="TIFF")
        window.handle_opened_files([str(tiff)])
        self.harness.wait_idle()
        self.assertEqual(len(opener.calls), 1)

    def test_building_the_window_checks_nothing(self):
        opener = self.use_opener(FakeOpener(release("9.0.0")))
        before = self.update_threads()
        self.make_window()
        self.harness.wait_idle()
        self.assertEqual(opener.calls, [])
        self.assertEqual(self.update_threads() - before, set())

    def test_a_test_that_sends_the_request_fails(self):
        """The shared startup stubs fail a test that reaches the update check."""
        from tests.startup_support import stub_startup_probes

        update_check = self.update_check

        class Careless(unittest.TestCase):
            def test_sends(inner):
                stub_startup_probes(inner)
                with contextlib.redirect_stderr(io.StringIO()):
                    update_check.check_for_update()

        outcome = unittest.TestResult()
        Careless("test_sends").run(outcome)
        problems = outcome.errors + outcome.failures
        self.assertFalse(outcome.wasSuccessful())
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("replace studio.update_check.urlopen", problems[0][1])


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class AppStartTests(unittest.TestCase):
    """ADR-0014 point 3: once per start, never again for more files."""

    @classmethod
    def setUpClass(cls):
        require_display()

    def test_the_app_checks_once_per_start(self):
        from gi.repository import Gio

        from studio import main

        built = []

        class FakeWindow:
            def __init__(self, application=None):
                self.application = application
                self.checks = 0
                self.opened = []
                built.append(self)

            def start_update_check(self):
                self.checks += 1

            def present(self):
                pass

            def handle_opened_files(self, paths):
                self.opened.append(paths)

        files = [Gio.File.new_for_path("/tmp/one.tiff")]
        with mock.patch.object(main, "StudioWindow", FakeWindow):
            app = main.StudioApp()
            app.do_activate()
            app.do_open(files, 1, "")
            app.do_open(files, 1, "")
        self.assertEqual(len(built), 1)
        self.assertEqual(built[0].checks, 1)
        self.assertEqual(built[0].opened, [["/tmp/one.tiff"], ["/tmp/one.tiff"]])


if __name__ == "__main__":
    unittest.main()
