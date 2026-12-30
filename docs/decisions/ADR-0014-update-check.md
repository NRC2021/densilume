# ADR-0014: The app checks GitHub for a new version

- Status: **PROPOSED**. On 2026-12-24 River decided that the app may check for a new
  version by itself, on by default
  (https://github.com/NRC2021/densilume/issues/389#issuecomment-8051139950). On 2026-12-30
  Luz agreed that River builds it after #402, and asked for this record
  (https://github.com/NRC2021/densilume/issues/389#issuecomment-8228509831). It takes
  effect when River and Luz have both signed it (see Approvals).
- Date: 2026-12-30
- Deciders: River (CEO, QA), Luz (CSE)
- Supersedes: nothing. It is the first exception to the app working offline.
- Related: #389 (the check); #425 (this record); #391 (the `Update` button); #388 and
  PR #415 (one version number, every release on GitHub); #255 and PR #402 (the shared
  toast); ADR-0013 and PR #421 (the name and the repository rename); ADR-0012
  (Preferences; theme rule 8)

## Context

Today nobody finds out about a new version unless they look at GitHub (#389). #388 got
things ready: the version is typed once, in `studio/version.py`, and every release is
published on GitHub for its tag, so GitHub's "latest release" is the real one. Tags look
like `1.1.2`, with no `v`; one old tag, `v0.0.1`, has one.

The app has never gone online. No rule in `AGENTS.md` or `CLAUDE.md` forbids it, but the
project has worked offline from the start: RES-07 records "Offline operation — HAVE"
(`research/combined_feature_baseline.md`), the SilverFast plan leaves out features that
"conflict with offline-first" (`docs/plans/silverfast-parity.md` §7), and ADR-0012's
theme rule 8 says "No network access". A check, however small, changes that, so Luz asked
for a numbered record.

GitHub's API documentation says: `releases/latest` returns the newest release that is
neither a draft nor a pre-release, and drafts are never visible without a login. Without a
login, the API allows 60 requests an hour from one IP address. It refuses a request with
no User-Agent and asks for the app's name there. A renamed repository's old address
redirects to the new one.

## Decision

1. **One exception.** The app makes one network request: this check. Any other network
   use needs its own record, and theme rule 8 is unchanged. The build PR adds this rule to
   the invariants in `CLAUDE.md`, and a test fails if any other module in `studio/` imports
   `urllib.request`, `http.client` or `socket`.
2. **Address.** `https://api.github.com/repos/NRC2021/densilume/releases/latest`. The
   repository name is one constant, changed by the PR that renames the repository
   (ADR-0013); older copies keep working through GitHub's redirect. A redirect is followed
   only to another `https://api.github.com/` address; anywhere else counts as a failure.
3. **When.** Once per start, in the background, on its own thread. It is not one of the
   startup checks, so the loading screen never waits for it. Opening more files into a
   running app doesn't check again. After a failure, the app tries again at the next start,
   never sooner.
4. **What is sent.** One HTTPS GET with only these headers: `User-Agent: Lumenosity`
   (only the app's name, River, 2026-12-30; `Densilume` if this lands before #419),
   `Accept: application/vnd.github+json`, and the `Host`, `Accept-Encoding` and
   `Connection` lines Python adds to every request. The version is left out, because the
   app compares versions itself. Python's default User-Agent, `Python-urllib/3.14`, is
   replaced, since it would reveal the Python version. No cookies, no login or token, no
   identifier, and nothing about the user, their files or the scanner. The certificate is
   checked (Python's default). GitHub still sees what any website sees: the IP address and
   the time.
5. **Off switch.** A setting, `check_for_updates`, on by default (River, 2026-12-24), in
   `settings.DEFAULTS`. Until Preferences exists it is a tickable item in the main menu,
   `Check for New Versions at Startup` (River, 2026-12-30); it moves into Preferences
   (ADR-0012) with the same label. With it off, nothing is requested. Turning it off while
   a check runs means the answer is ignored.
6. **What is read.** At most 1 MiB of the answer, as JSON. Only `tag_name`, `draft` and
   `prerelease` are used. A draft or pre-release is ignored, even though `releases/latest`
   already leaves them out.
7. **How versions are compared.** One leading `v` is dropped. What is left must be numbers
   separated by dots; missing parts count as 0 (`1.2` equals `1.2.0`). Each part compares
   as a number, so 1.10.0 is newer than 1.9.0. A tag that doesn't fit, such as
   `1.2.0-rc1`, is ignored. The app's own version comes from `studio/version.py`.
8. **When a newer release exists.** One #402 toast, shown after the loading screen closes
   (River chose the text, the button and how long it stays on 2026-12-30):
   - text: `Version 1.2.0 is available`;
   - button: `Open Release Page`, which opens
     `https://github.com/NRC2021/densilume/releases/tag/<tag>` in the browser. The address
     is built from the constant and the checked tag, never taken from the answer;
   - it stays until closed.

   The button is added to #402's toast in its one shared place, so later toasts can use it.
   Nothing is downloaded or installed. The same version, an older one or no answer shows
   nothing.
9. **Failures.** No connection, a timeout, a refusal (including GitHub's hourly limit), an
   error status, a redirect elsewhere, unreadable JSON or a tag that doesn't fit: each
   writes one line to standard error and shows nothing. The timeout is 10 seconds, for
   connecting and for each read. The check never holds up quitting.
10. **Build rules.** The service module uses only the standard library (`urllib`, `json`),
    imports no GTK, and returns a result instead of raising; the window takes it through
    `GLib.idle_add`. Tests never contact GitHub: they replace `urlopen`, and a guard fails
    if a test that starts the app or the window makes a real request. Each new test fails
    first, and together they cover the issue's checkboxes, including the exact headers.
    `docs/USER_MANUAL.md` covers the message, the setting and what is sent, quoting the
    labels exactly. There is no new dependency, so no licence audit.
11. **Not decided here.** Downloading and installing (#391): #391 amends this record
    before it is built. If the app goes to Flathub, Flatpak delivers updates itself, and
    that packaging decides whether its build keeps the check.

## Consequences

**Positive:**

- people learn about a new version without watching GitHub;
- the one time the app goes online is written down, narrow, and enforced by a test.

**Negative:**

- the app goes online without asking first, as River decided; the manual and the menu item
  say so, and GitHub sees the IP address of every copy that checks;
- copies installed before this change never show the message, and need one update by hand;
- the message comes back at every start until the user updates or turns the check off;
- many starts from one network can reach GitHub's hourly limit; the check then fails
  quietly.

**Unchanged:**

- every hard constraint in `AGENTS.md`;
- every feature works with no network;
- the release rule: the next release waits until every open issue is closed.

## Approvals

River signs for product and Luz for architecture, each with the date:

- **River (product):** ____________________  Date: __________
- **Luz (architecture):** ____________________  Date: __________

Filling them is #425's by-hand check.
