"""Integration check for issue #2 against real adapters.

Simulates the issue's failure (a tool that is missing) by pointing
the NegPy adapter at nonexistent paths — the persisted tools are
never touched — and runs it alongside two real adapters on the
shared test scan. PASS requires: the broken adapter fails fast with
an actionable suggestion, and both real adapters still complete with
output files.

Run from the repo root:  python3 tests/integration_recovery.py
"""

import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from studio.adapters import DarktableAdapter, MinilabAdapter, NegPyAdapter
from studio.adapters.recovery import run_with_recovery

INPUT = str(Path.home() / "Downloads" / "Test.tiff")
OUT_ROOT = Path("/tmp/opencode/issue2-verify")
OPTIONS = {"max_retries": 1, "retry_backoff": 0.5, "timeout": 600}


def main():
    if not Path(INPUT).exists():
        print(f"FAIL: missing input scan {INPUT}")
        return 1
    shutil.rmtree(OUT_ROOT, ignore_errors=True)

    broken = NegPyAdapter(
        appimage_path="/nonexistent/negpy.AppImage",
        squashfs_dir="/nonexistent/negpy-squashfs",
    )
    adapters = [
        ("negpy (simulated missing tool)", broken, True),
        ("darktable (real)", DarktableAdapter(), False),
        ("minilab (real)", MinilabAdapter(), False),
    ]

    passed = True
    for label, adapter, expect_failure in adapters:
        out_dir = OUT_ROOT / adapter.name
        result = run_with_recovery(adapter, INPUT, str(out_dir), OPTIONS)
        if expect_failure:
            ok = (
                result.exit_code != 0
                and any("gave up after 1 attempt(s)" in w for w in result.warnings)
                and any("Tool unavailable" in w for w in result.warnings)
            )
            note = "failed fast with a clear suggestion"
        else:
            ok = result.exit_code == 0 and bool(result.outputs)
            note = "completed despite the other adapter failing"
        print(f"[{'PASS' if ok else 'FAIL'}] {label}: {note}")
        print(f"       exit={result.exit_code} outputs={result.outputs}")
        for warning in result.warnings:
            print(f"       warning: {warning}")
        passed = passed and ok

    print("INTEGRATION " + ("PASS" if passed else "FAIL"))
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
