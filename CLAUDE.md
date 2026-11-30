# CLAUDE.md

## Quick reference for Claude Code agents

This file provides the essential context for working on Pickle Negatives.
For full details, read `AGENTS.md`.

## What this project is

A GTK4/libadwaita desktop application called **Pickle Negatives Studio** for
scanning, converting, comparing, and archiving film negatives on Linux
(Ubuntu 26.04). It orchestrates five existing open-source converter tools
(NegPy, darktable, Negative Vibes, minilab, FilmScanKit) and wraps SANE
for 8-bit scanner acquisition from an Epson Perfection V550.

## Key files

| File | Purpose |
|---|---|
| `studio/main.py` | GTK app entry point |
| `studio/adapters/base.py` | Adapter contract — read this before writing adapters |
| `studio/adapters/__init__.py` | `get_all_adapters()` — returns all five |
| `studio/acquire.py` | Scanner acquisition via `scanimage` |
| `studio/export.py` | Export/archive with manifests |
| `studio/ui/window.py` | Main window, 7-page navigation |
| `TASK_BOARD.md` | Current task state |
| `CHANGELOG.md` | Release notes |
| `docs/LEGAL_COMPLIANCE.md` | License analysis |
| `AGENTS.md` | Full agent instructions — read this |

## Commands

```bash
# Launch the GUI
python3 -m studio

# Or via launcher
~/.local/bin/pickle-negatives-studio

# Test adapters
python3 -c "
import sys; sys.path.insert(0, '.')
from studio.adapters import get_all_adapters
for a in get_all_adapters():
    print(f'{a.name}: available={a.is_available()}')
"

# Test scanner
python3 -c "
import sys; sys.path.insert(0, '.')
from studio.acquire import is_scanner_healthy
print(is_scanner_healthy())
"
```

## Constraints

- GPL-3.0 license
- No sudo, no pip, no VueScan, no reverse engineering
- Original scans are never modified
- Git at `~/.local/bin/git`; commit as `Boss Pickle <boss-pickle@localhost>`
- 16-bit acquisition is a verified hardware limitation — don't try to "fix" it
- Current release: 1.0.1 (2026-11-29); the next release has no fixed
  number yet — it waits until all open GitHub Issues are resolved

## Dependencies (external, not bundled)

Tools at `~/.local/opt/pickle-negatives/` — see `AGENTS.md` for full list.
