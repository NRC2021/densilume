# Investigation: Issue #11 — right-click "Open With" launch crash

**Issue:** https://github.com/NRC2021/pickle-negatives/issues/11
**Date:** 2026-11-29 · **Investigator:** Big Pickle (planner session)
**Status:** COMPLETE — root cause confirmed, fix validated by probe
**Handoff:** [`issue-11-right-click-launch-crash-fix.md`](issue-11-right-click-launch-crash-fix.md)

---

## Goal

Determine why Pickle Negatives Studio "crashes" when the user right-clicks a
TIFF in the file manager and opens it with the app, and validate a fix
direction before writing the implementation plan.

## Method

Hypothesis-driven, cheapest evidence first, and never trust a fix direction
that has not been probed on this host:

1. Reproduce the reported path exactly (the file manager invokes the
   launcher with the file as an argument — `%F`).
2. Establish a baseline: does the app launch at all, unaided?
3. Isolate the failing layer: launcher script → entry point → application
   object.
4. Audit the code path that turns command-line arguments into windows.
5. Confirm which component emits the observed error.
6. Probe the fix direction empirically before proposing it.

## Steps and results

| # | Step | Result |
|---|------|--------|
| 1 | `timeout 10 ~/.local/bin/pickle-negatives-studio ~/Downloads/Test.tiff` | `GLib-GIO-CRITICAL **: This application can not open files.` — **exit 1**, no window. Reproduces the reported crash deterministically |
| 2 | Same with two files (`Test.tiff`, `~/Pictures/film-scans/default.tiff`) | Identical: critical + exit 1 |
| 3 | `timeout 8 ~/.local/bin/pickle-negatives-studio` (no arguments) | **exit 124** — window stayed up the full 8 s. Baseline is healthy; only the with-file path fails |
| 4 | `timeout 8 python3 -m studio ~/Downloads/Test.tiff` | Same critical but **exit 0** — secondary bug: the module entry point swallows the exit code |
| 5 | Audit `studio/main.py` | Line 22: `flags=Gio.ApplicationFlags.FLAGS_NONE` — the application declares it cannot open files |
| 6 | Audit `~/.local/share/applications/pickle-negatives-studio.desktop` | `MimeType=image/tiff;` and `Exec=... %F` — the desktop integration promises the app can open files. Direct contradiction of finding 5 |
| 7 | Audit launcher `~/.local/bin/pickle-negatives-studio` | Clean: execs `studio_entry.py`, passes `"$@"` through, no stale `GSK_RENDERER` |
| 8 | `strings /usr/lib/x86_64-linux-gnu/libgio-2.0.so.0 \| grep "can not open"` | Message present in libgio — emitted by GLib's `GApplication` when positional file arguments are given without `HANDLES_OPEN` |
| 9 | Probe: minimal `Adw.Application` with `HANDLES_OPEN` + `do_open`, launched with a TIFF | Launched cleanly, no critical, `do_open` received the file. First attempt used the common `do_open(self, files, hint)` signature and raised `TypeError: takes 3 positional arguments but 4 were given` — **this PyGObject build passes `(files, n_files, hint)`** |
| 10 | Check for stale processes / squatted D-Bus name (`pgrep`, `ListNames`, `~/.local/share/dbus-1/services`) | None found |

## Findings

- **F1 — Root cause (primary):** `studio/main.py` builds the application with
  `Gio.ApplicationFlags.FLAGS_NONE`, while the installed desktop entry
  advertises `MimeType=image/tiff;` with `Exec=… %F`. The file manager passes
  the TIFF as a positional argument; GLib's `GApplication` rejects positional
  file arguments without `HANDLES_OPEN`, prints
  `GLib-GIO-CRITICAL **: This application can not open files.`, and
  `g_application_run()` returns before any window is created. Because the
  desktop entry sets `Terminal=false`, the user sees nothing — a silent crash.
- **F2 — Secondary bug:** `studio/__main__.py` calls `main()` without
  `sys.exit(...)`, so the `python3 -m studio` path always exits 0, masking
  any launch failure from scripts and future CI.
- **F3 — Host-specific vfunc signature:** on this host (Ubuntu 26.04.1,
  Python 3.14.4, GTK 4.22.4), `do_open` is invoked as
  `do_open(self, files, n_files, hint)` — the file count is a separate
  argument. Verified empirically; the frequently documented
  `do_open(self, files, hint)` form raises `TypeError` here.
- **F4 — Signal semantics:** with file arguments, `GApplication` emits
  `open` **instead of** `activate`, so the open handler must create and
  present the window itself; it cannot rely on `do_activate`.

## Hypotheses ruled out

- **GSK_RENDERER regression (fixed in `a76e520`)** — no `GSK_RENDERER` in the
  launcher or the environment; plain launches work.
- **Launcher script defect** — verified clean; it simply `exec`s
  `studio_entry.py`.
- **`.desktop` Exec defect** — correct: real path, `%F`, passes through.
- **Icon / StartupWMClass problems** — do not affect process launch.
- **Stale D-Bus name squatting** — no leftover processes or bus names. A
  one-off `Failed to register … No such interface 'org.gtk.Actions'` error
  appeared only when two instances were launched *simultaneously* (race on
  the `org.picklenegatives.Studio` name). **Operational note for all future
  agents: never start two instances at the same time while testing.**

## Fix direction (validated)

`HANDLES_OPEN` + `do_open` routing opened TIFFs into the existing workflow
hooks: `ConvertPage.set_input_path()` for a single file (the same path a
completed scan takes, including `_last_scan_path` for the Export pane) and
`QueuePage._add_to_queue()` for several. No `.desktop` or launcher changes
required — they are already correct and become functional once the app
handles opens. See the implementation plan for exact code.

### Probe transcript (evidence for F3/F4)

```console
$ timeout 8 python3 /tmp/opencode/handles_open_probe.py /home/river/Downloads/Test.tiff
do_open called with 3 args:
  arg[0] = list: [<__gi__.GLocalFile object at 0x7cf61b92ed00 (GLocalFile at 0xed488c0)>]
  arg[1] = int: 1
  arg[2] = str: ''
  received file: /home/river/Downloads/Test.tiff
PROBE SUCCESS: app launched with a file argument and reached do_open
PROBE EXIT CODE: 0
```
