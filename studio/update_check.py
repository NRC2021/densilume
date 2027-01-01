"""The update check: is a newer release out? (issue #389, ADR-0014)

This is the one place the app goes online (ADR-0014 point 1). Once per
start the app asks GitHub for the latest release of this repository and
compares its tag with :data:`studio.version.VERSION`. This module is that
request and that comparison. It uses the standard library only
(``urllib``, ``json``), imports no GTK and never raises:
:func:`check_for_update` returns a :class:`CheckResult`. The window runs
it on a worker thread and takes the result back through
``GLib.idle_add``.

**What is sent** (point 4): one HTTPS GET to :data:`LATEST_RELEASE_URL`
with only the headers in :data:`HEADERS` — the app's name as the
User-Agent (it replaces Python's default, ``Python-urllib/3.x``, which
would give away the Python version) and GitHub's JSON media type — plus
the ``Host``, ``Accept-Encoding`` and ``Connection`` lines Python adds to
every request. No version, cookie, login, token or identifier, and
nothing about the person, their files or the scanner. The certificate is
checked (Python's default). A redirect is followed only to another
``https://api.github.com/`` address; anywhere else is a failure
(point 2).

**What is read** (points 6 and 7): at most :data:`MAX_ANSWER_BYTES` of
the answer, as JSON, and only its ``tag_name``, ``draft`` and
``prerelease``. A draft or a pre-release is ignored. A version is one
optional leading ``v`` and then numbers separated by dots; missing parts
count as 0 (``1.2`` equals ``1.2.0``) and each part compares as a number
(``1.10.0`` is newer than ``1.9.0``). A tag that doesn't fit, such as
``1.2.0-rc1``, is a failure.

**Failures** (point 9): no connection, a timeout (:data:`TIMEOUT_SECONDS`,
for connecting and for each read), a refusal or an error status
(GitHub's hourly limit included), a redirect elsewhere, an unreadable
answer or a tag that doesn't fit. Each writes one line to standard error
and the app shows nothing.

Tests never contact GitHub: they replace :func:`urlopen`, the one
function that sends anything (point 10).

Issue: https://github.com/NRC2021/densilume/issues/389

Run the tests from the repo root:

    GTK_A11Y=none python3 -m unittest tests.test_update_check -v
"""

import json
import sys
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass

from . import version

#: The app's name, and the whole User-Agent (ADR-0014 point 4), typed
#: here and nowhere else.
APP_NAME = "Lumenosity"
#: The repository on GitHub, ``owner/name``, typed here and nowhere else.
#: The repository rename (ADR-0013) changes this one line; copies built
#: before it keep working through GitHub's redirect.
REPOSITORY = "NRC2021/densilume"
#: The only host the check talks to.
API_HOST = "api.github.com"
#: The address the check asks (ADR-0014 point 2).
LATEST_RELEASE_URL = f"https://{API_HOST}/repos/{REPOSITORY}/releases/latest"
#: The page the toast's button opens. It is built from :data:`REPOSITORY`
#: and the checked tag, never taken from GitHub's answer.
RELEASE_PAGE_URL = "https://github.com/{repository}/releases/tag/{tag}"
#: Every header the check adds; Python adds only Host, Accept-Encoding
#: and Connection (ADR-0014 point 4).
HEADERS = {
    "User-Agent": APP_NAME,
    "Accept": "application/vnd.github+json",
}
#: Seconds to wait for the connection, and for each read.
TIMEOUT_SECONDS = 10
#: The most of the answer that is read: 1 MiB.
MAX_ANSWER_BYTES = 1024 * 1024

#: The setting that turns the check on and off (``settings.DEFAULTS``).
SETTING = "check_for_updates"
#: The tickable main-menu item bound to :data:`SETTING`. It moves into
#: Preferences (ADR-0012) with the same label.
MENU_LABEL = "Check for New Versions at Startup"
#: The toast for a newer release, and its one button.
NEWER_TOAST_TEXT = "Version {version} is available"
RELEASE_PAGE_BUTTON = "Open Release Page"
#: The one line a failure writes to standard error.
FAILURE_LOG = "Update check failed: {reason}"
#: The longest reason that line spells out.
REASON_LIMIT = 300

#: What a check found (:attr:`CheckResult.outcome`).
NEWER = "newer"          # a newer release: the toast is shown
NOT_NEWER = "not-newer"  # the same version or an older one: nothing
IGNORED = "ignored"      # a draft or a pre-release: nothing
FAILED = "failed"        # one line on standard error, nothing shown


@dataclass(frozen=True)
class CheckResult:
    """What one check found.

    ``outcome`` is :data:`NEWER`, :data:`NOT_NEWER`, :data:`IGNORED` or
    :data:`FAILED`; ``tag`` is the latest release's tag when it was read,
    and ``reason`` says why a check failed.
    """

    outcome: str
    tag: str | None = None
    reason: str = ""

    @property
    def is_newer(self):
        """True when a newer release is out: the only case that shows anything."""
        return self.outcome == NEWER

    @property
    def version(self):
        """The newer release's version as the toast names it (no leading ``v``)."""
        if not self.is_newer:
            return None
        return self.tag[1:] if self.tag.startswith("v") else self.tag

    @property
    def release_page_url(self):
        """The newer release's page, built from :data:`REPOSITORY` and its tag."""
        if not self.is_newer:
            return None
        return RELEASE_PAGE_URL.format(repository=REPOSITORY, tag=self.tag)


class RedirectRefused(urllib.error.URLError):
    """GitHub redirected the check away from ``https://api.github.com/``."""

    def __init__(self, target):
        super().__init__(f"redirect to {target}")
        self.target = target


# --- versions ---------------------------------------------------------------


def parse_version(text):
    """``text`` as a tuple of numbers, or None when it doesn't fit.

    One leading ``v`` is dropped; what is left must be numbers (ASCII
    digits) separated by single dots: ``1.2.0``, ``v0.0.1`` and ``1.2``
    fit, ``1.2.0-rc1``, ``1..2``, ``vv1.2``, ``" 1.2"`` and an empty tag
    do not.
    """
    if not isinstance(text, str):
        return None
    if text.startswith("v"):
        text = text[1:]
    parts = text.split(".")
    if not all(part and part.isascii() and part.isdigit() for part in parts):
        return None
    try:
        return tuple(int(part) for part in parts)
    except ValueError:  # a part too long for Python to turn into a number
        return None


def is_newer(candidate, current):
    """True when version tuple ``candidate`` is later than ``current``.

    Missing parts count as 0, so ``(1, 2)`` equals ``(1, 2, 0)``; each
    part compares as a number, so ``(1, 10, 0)`` is later than
    ``(1, 9, 0)``.
    """
    width = max(len(candidate), len(current))
    return candidate + (0,) * (width - len(candidate)) > current + (0,) * (
        width - len(current)
    )


# --- the request -------------------------------------------------------------


def is_api_address(url):
    """True for an ``https://api.github.com/`` address (a redirect may go there)."""
    try:
        parts = urllib.parse.urlsplit(url)
        port = parts.port
    except ValueError:
        return False
    return (
        parts.scheme == "https"
        and parts.hostname == API_HOST
        and port in (None, 443)
        and parts.username is None
        and parts.password is None
    )


class _ApiOnlyRedirects(urllib.request.HTTPRedirectHandler):
    """Follows a redirect only to another ``https://api.github.com/`` address."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not is_api_address(newurl):
            try:
                fp.close()
            except Exception:
                pass
            raise RedirectRefused(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def urlopen(request, timeout):
    """Send ``request`` and return the response: the app's one network call.

    The opener has Python's usual handlers, except that a redirect away
    from ``https://api.github.com/`` raises :class:`RedirectRefused`, and
    it adds no header of its own, so Python's default User-Agent is never
    sent. The certificate check is Python's default. Tests replace this
    function; nothing else in the app sends a request.
    """
    opener = urllib.request.build_opener(_ApiOnlyRedirects)
    opener.addheaders = []
    return opener.open(request, timeout=timeout)


def build_request():
    """The check's GET request: the fixed address and :data:`HEADERS` only."""
    return urllib.request.Request(LATEST_RELEASE_URL, headers=dict(HEADERS), method="GET")


def read_capped(response, limit=MAX_ANSWER_BYTES):
    """At most ``limit`` bytes of ``response``; the rest is never read."""
    chunks = []
    remaining = limit
    while remaining > 0:
        chunk = response.read(remaining)
        if not chunk:
            break
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


# --- the check ---------------------------------------------------------------


def check_for_update(current=None):
    """Ask GitHub whether a release newer than ``current`` is out.

    ``current`` defaults to :data:`studio.version.VERSION`. Returns a
    :class:`CheckResult` and never raises; a failure also writes one line
    to standard error. Blocks for up to :data:`TIMEOUT_SECONDS` per
    network step, so the app runs it on a worker thread.
    """
    try:
        return _check(version.VERSION if current is None else current)
    except Exception as error:  # never raise: the window only reads results
        return _failed(f"unexpected error: {error!r}")


def _check(current):
    own = parse_version(current)
    if own is None:
        return _failed(f"the app's own version {current!r} is not a dotted number")
    try:
        response = urlopen(build_request(), timeout=TIMEOUT_SECONDS)
        try:
            data = read_capped(response)
        finally:
            response.close()
    except RedirectRefused as error:
        return _failed(
            f"GitHub redirected the check to {error.target}, "
            f"which is not https://{API_HOST}/"
        )
    except urllib.error.HTTPError as error:
        error.close()
        return _failed(f"GitHub answered {error.code} {error.reason}")
    except urllib.error.URLError as error:
        if isinstance(error.reason, TimeoutError):
            return _failed(f"no answer from GitHub within {TIMEOUT_SECONDS} seconds")
        return _failed(f"no connection to GitHub ({error.reason})")
    except TimeoutError:
        return _failed(f"no answer from GitHub within {TIMEOUT_SECONDS} seconds")
    except OSError as error:
        return _failed(f"the connection to GitHub failed ({error})")

    try:
        answer = json.loads(data)
    except (ValueError, RecursionError) as error:
        return _failed(f"GitHub's answer is not readable JSON ({type(error).__name__})")
    if not isinstance(answer, dict):
        return _failed("GitHub's answer is not a release")

    tag = answer.get("tag_name")
    tag = tag if isinstance(tag, str) else None
    # releases/latest never returns a draft or a pre-release; if it ever
    # does, it is ignored rather than offered (ADR-0014 point 6).
    if answer.get("draft") or answer.get("prerelease"):
        return CheckResult(IGNORED, tag=tag)
    latest = parse_version(tag)
    if latest is None:
        shown = _one_line(repr(answer.get("tag_name")), 80)
        return _failed(f"the latest release's tag {shown} is not a dotted number")
    if is_newer(latest, own):
        return CheckResult(NEWER, tag=tag)
    return CheckResult(NOT_NEWER, tag=tag)


def _one_line(text, limit=REASON_LIMIT):
    """``text`` on one line, at most ``limit`` characters."""
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _failed(reason):
    """Write the one failure line to standard error; return the result."""
    reason = _one_line(reason)
    stream = sys.stderr
    if stream is not None:
        try:
            print(FAILURE_LOG.format(reason=reason), file=stream, flush=True)
        except (OSError, ValueError):
            pass
    return CheckResult(FAILED, reason=reason)
