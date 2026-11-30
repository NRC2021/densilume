#!/bin/bash
# Densilume Studio — user-local uninstaller (GitHub issue #6).
#
# Removes exactly what install.sh created — nothing else:
#   - ~/.local/share/densilume/           (installed application)
#   - ~/.local/bin/densilume       (launcher)
#   - ~/.local/share/applications/densilume.desktop
#   - ~/.local/share/icons/hicolor/256x256/apps/densilume.png
#
# Deliberately NOT touched:
#   - the repository checkout (this script never writes outside $HOME
#     user-local paths, and never touches the source tree)
#   - ~/.config/densilume/ (user settings — preserved on purpose,
#     see the note printed at the end)
#
# Safe to re-run: already-removed items are reported and skipped.
#
# Part of the Densilume project (GPL-3.0).

set -euo pipefail

PREFIX="$HOME/.local"
INSTALL_ROOT="$PREFIX/share/densilume"
LAUNCHER="$PREFIX/bin/densilume"
DESKTOP_ENTRY="$PREFIX/share/applications/densilume.desktop"
ICON_FILE="$PREFIX/share/icons/hicolor/256x256/apps/densilume.png"
SETTINGS_DIR="$HOME/.config/densilume"

say() { printf '%s\n' "$*"; }

say "Densilume Studio — uninstall"
say ""

# Installed application files.
if [ -d "$INSTALL_ROOT" ]; then
    rm -rf "$INSTALL_ROOT"
    say "Removed:   $INSTALL_ROOT"
else
    say "Not present (already clean): $INSTALL_ROOT"
fi

# Single files: launcher, desktop entry, icon.
for artifact in "$LAUNCHER" "$DESKTOP_ENTRY" "$ICON_FILE"; do
    if [ -e "$artifact" ] || [ -L "$artifact" ]; then
        rm -f "$artifact"
        say "Removed:   $artifact"
    else
        say "Not present (already clean): $artifact"
    fi
done

# Refresh desktop/icon caches (best effort, never fatal).
if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database "$PREFIX/share/applications" || true
fi
if command -v gtk-update-icon-cache >/dev/null 2>&1 && [ -d "$PREFIX/share/icons/hicolor" ]; then
    gtk-update-icon-cache --force --ignore-theme-index --quiet "$PREFIX/share/icons/hicolor" || true
fi

# User settings are intentionally preserved.
say ""
if [ -d "$SETTINGS_DIR" ]; then
    say "Note: user settings were left in place at $SETTINGS_DIR"
    say "      (delete that directory manually if you want a full reset)."
else
    say "No user settings found at $SETTINGS_DIR — nothing to preserve."
fi
say "The repository checkout and your scans were not touched."
say "Uninstall complete."
