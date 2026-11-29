#!/bin/bash
# Pickle Negatives Studio — user-local uninstaller (GitHub issue #6).
#
# Removes exactly what install.sh created — nothing else:
#   - ~/.local/share/pickle-negatives/           (installed application)
#   - ~/.local/bin/pickle-negatives-studio       (launcher)
#   - ~/.local/share/applications/pickle-negatives-studio.desktop
#   - ~/.local/share/icons/hicolor/128x128/apps/pickle-negatives-studio.png
#
# Deliberately NOT touched:
#   - the repository checkout (this script never writes outside $HOME
#     user-local paths, and never touches the source tree)
#   - ~/.config/pickle-negatives/ (user settings — preserved on purpose,
#     see the note printed at the end)
#
# Safe to re-run: already-removed items are reported and skipped.
#
# Part of the Pickle Negatives project (GPL-3.0).

set -euo pipefail

PREFIX="$HOME/.local"
INSTALL_ROOT="$PREFIX/share/pickle-negatives"
LAUNCHER="$PREFIX/bin/pickle-negatives-studio"
DESKTOP_ENTRY="$PREFIX/share/applications/pickle-negatives-studio.desktop"
ICON_FILE="$PREFIX/share/icons/hicolor/128x128/apps/pickle-negatives-studio.png"
SETTINGS_DIR="$HOME/.config/pickle-negatives"

say() { printf '%s\n' "$*"; }

say "Pickle Negatives Studio — uninstall"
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
