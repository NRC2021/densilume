#!/bin/bash
# Densilume Studio — user-local installer (GitHub issue #6).
#
# Installs the application without sudo, entirely under $HOME:
#   - studio/ package   -> ~/.local/share/densilume/studio/
#   - desktop launcher  -> ~/.local/bin/densilume
#   - .desktop entry    -> ~/.local/share/applications/densilume.desktop
#   - hicolor icon      -> ~/.local/share/icons/hicolor/256x256/apps/densilume.png
#
# Verifies runtime dependencies first: python3, PIL and GTK4/libadwaita
# are required (install aborts if missing); scanimage and the converter
# adapters are optional (warnings only — the app remains usable for
# scanning/conversion with whichever tools are present).
#
# Idempotent: safe to re-run over an existing installation. The new
# studio/ copy is made beside the installed one, checked, and only then
# swapped in (issue #390), so a failed copy leaves the old version working
# and files deleted from the source tree never linger. Only studio/
# is replaced: everything else in ~/.local/share/densilume/ (the archive
# of projects, rolls, ratings and tags, archive.db and its -wal/-shm
# files, issue #114) is kept, as user settings are.
#
# Part of the Densilume project (GPL-3.0).

set -euo pipefail

# --- locations -------------------------------------------------------------

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SRC_STUDIO="$REPO_DIR/studio"
SRC_ICON="$REPO_DIR/docs/icon.png"

PREFIX="$HOME/.local"
INSTALL_ROOT="$PREFIX/share/densilume"
INSTALL_STUDIO="$INSTALL_ROOT/studio"
LAUNCHER="$PREFIX/bin/densilume"
DESKTOP_ENTRY="$PREFIX/share/applications/densilume.desktop"
ICON_DIR="$PREFIX/share/icons/hicolor/256x256/apps"
ICON_FILE="$ICON_DIR/densilume.png"

# --- message helpers -------------------------------------------------------

say()  { printf '%s\n' "$*"; }
warn() { printf 'WARNING: %s\n' "$*" >&2; }
die()  { printf 'ERROR: %s\n' "$*" >&2; exit 1; }

# --- sanity: the source tree must be present -------------------------------

[ -d "$SRC_STUDIO" ] || die "studio/ not found next to install.sh (run from the repository checkout)"

# The one place the version is typed (issue #388).
VERSION="$(sed -n 's/^VERSION = "\([^"]*\)"$/\1/p' "$REPO_DIR/studio/version.py")"
[ -n "$VERSION" ] || die "could not read the version from studio/version.py"

say "Densilume Studio — installation"
say "  source:        $REPO_DIR"
say "  install root:  $INSTALL_ROOT"
say ""

# --- required dependencies (abort on failure) ------------------------------

say "Checking required dependencies..."
missing=0

if command -v python3 >/dev/null 2>&1; then
    say "  python3:          $(command -v python3)"
else
    warn "  python3:          NOT FOUND"
    missing=1
fi

if python3 -c "import PIL" 2>/dev/null; then
    say "  PIL (Pillow):     ok"
else
    warn "  PIL (Pillow):     NOT FOUND (python3 -c 'import PIL' failed)"
    missing=1
fi

if python3 -c "import gi; gi.require_version('Gtk','4.0'); gi.require_version('Adw','1'); from gi.repository import Gtk, Adw" 2>/dev/null; then
    say "  GTK 4 + Adw 1:    ok (PyGObject)"
else
    warn "  GTK 4 + Adw 1:    NOT FOUND (PyGObject/gi with Gtk 4.0 and Adw 1 required)"
    missing=1
fi

if [ "$missing" -ne 0 ]; then
    die "required dependencies missing — install the packages provided by your distribution and re-run"
fi
say "All required dependencies are present."
say ""

# --- optional: scanner backend (warn only) ---------------------------------

say "Checking optional dependencies..."
if command -v scanimage >/dev/null 2>&1; then
    say "  scanimage:        $(command -v scanimage)"
else
    warn "  scanimage not found on PATH — scanning will be unavailable"
    warn "  (the app stays fully usable for conversion and library features)"
fi

# --- copy studio/ beside the installed one, check it, then swap (#390) ------
# The new version is copied into a staging folder next to the installed
# one and checked there. Only then are the two swapped, so a copy that
# fails partway (a full disk, say) leaves the installed version untouched.
# Only the studio/ package is replaced. $INSTALL_ROOT also holds the
# user's archive (archive.db, #114), which an update must never delete.

STAGE_STUDIO="$INSTALL_ROOT/.studio.new"
OLD_STUDIO="$INSTALL_ROOT/.studio.old"

say ""
say "Installing application files to $INSTALL_STUDIO ..."
mkdir -p "$INSTALL_ROOT"

# An earlier run that was killed between its two renames leaves the
# installed version parked in .studio.old: put it back first.
if [ -d "$OLD_STUDIO" ] && [ ! -e "$INSTALL_STUDIO" ] && [ ! -L "$INSTALL_STUDIO" ]; then
    say "  restoring the previous installation left by an interrupted update"
    mv "$OLD_STUDIO" "$INSTALL_STUDIO" \
        || die "could not restore the previous installation from $OLD_STUDIO"
fi
rm -rf "$STAGE_STUDIO" "$OLD_STUDIO"

say "  copying the new version to $STAGE_STUDIO"
if ! cp -a "$SRC_STUDIO" "$STAGE_STUDIO"; then
    rm -rf "$STAGE_STUDIO"
    die "copying the new version failed (disk full?). Nothing was changed: the previous installation is still in place."
fi
# Drop bytecode caches from the source checkout: the installed copy
# regenerates its own on first run.
find "$STAGE_STUDIO" -type d -name __pycache__ -prune -exec rm -rf {} +

expected_files="$(find "$SRC_STUDIO" -type d -name __pycache__ -prune -o -type f -print | wc -l)"
staged_files="$(find "$STAGE_STUDIO" -type f | wc -l)"
if [ ! -f "$STAGE_STUDIO/__main__.py" ] || [ "$staged_files" -ne "$expected_files" ]; then
    rm -rf "$STAGE_STUDIO"
    die "the new copy is incomplete ($staged_files of $expected_files files). Nothing was changed: the previous installation is still in place."
fi
say "  checked $staged_files files"

if [ -e "$INSTALL_STUDIO" ] || [ -L "$INSTALL_STUDIO" ]; then
    say "  swapping out the previous installation"
    if ! mv "$INSTALL_STUDIO" "$OLD_STUDIO"; then
        rm -rf "$STAGE_STUDIO"
        die "could not move the previous installation aside. Nothing was changed: the previous installation is still in place."
    fi
fi
if ! mv "$STAGE_STUDIO" "$INSTALL_STUDIO"; then
    if [ -d "$OLD_STUDIO" ]; then
        if mv "$OLD_STUDIO" "$INSTALL_STUDIO"; then
            rm -rf "$STAGE_STUDIO"
            die "could not put the new version in place. The previous installation was put back."
        fi
        die "could not put the new version in place, and the previous installation could not be put back. It is saved at $OLD_STUDIO (rename it to $INSTALL_STUDIO)."
    fi
    rm -rf "$STAGE_STUDIO"
    die "could not put the new version in place."
fi
if [ -e "$OLD_STUDIO" ] && ! rm -rf "$OLD_STUDIO"; then
    warn "  could not remove the previous version at $OLD_STUDIO (safe to delete by hand)"
fi
say "  installed $staged_files files"

# --- optional: converter adapters, probed FROM THE INSTALLED COPY -----------

say ""
say "Converter adapters (optional — warnings only):"
ADAPTER_PROBE="import sys; sys.path.insert(0,'.'); from studio.adapters import get_all_adapters; [print(a.name, a.is_available()) for a in get_all_adapters()]"
adapter_report=""
if adapter_report="$(cd "$INSTALL_ROOT" && python3 -c "$ADAPTER_PROBE")"; then
    if [ -n "$adapter_report" ]; then
        while read -r adapter_name adapter_state; do
            [ -n "$adapter_name" ] || continue
            if [ "$adapter_state" = "True" ]; then
                say "  adapter available:   $adapter_name"
            else
                warn "  adapter unavailable: $adapter_name (conversion via this tool is disabled)"
            fi
        done <<<"$adapter_report"
    else
        warn "  no converter adapters reported"
    fi
else
    warn "  could not enumerate adapters from the installed copy"
    warn "  (adapters are optional; the application itself is unaffected)"
fi

# --- launcher ---------------------------------------------------------------

say ""
say "Installing launcher to $LAUNCHER ..."
mkdir -p "$PREFIX/bin"
cat >"$LAUNCHER" <<'LAUNCHER_EOF'
#!/bin/bash
# Densilume Studio — desktop launcher (installed copy)
# Part of the Densilume project (GPL-3.0)
# Generated by install.sh — re-run install.sh to update; do not edit.

APP_ROOT="$HOME/.local/share/densilume"
STUDIO_DIR="$APP_ROOT/studio"

if [ ! -d "$STUDIO_DIR" ]; then
    echo "Error: Densilume Studio not installed at $APP_ROOT" >&2
    notify-send "Densilume Studio" "Application files not found at $APP_ROOT" -i dialog-error 2>/dev/null
    exit 1
fi

# Launch the GTK4 application from the installed copy.
# Do NOT set GSK_RENDERER — let GTK choose its default renderer
# for this system.
cd "$APP_ROOT"
exec python3 -m studio "$@"
LAUNCHER_EOF
chmod +x "$LAUNCHER"
say "  launcher installed and made executable"

# --- .desktop entry ---------------------------------------------------------

say "Installing desktop entry to $DESKTOP_ENTRY ..."
mkdir -p "$PREFIX/share/applications"
cat >"$DESKTOP_ENTRY" <<DESKTOP_EOF
[Desktop Entry]
Type=Application
Name=Densilume Studio
GenericName=Film Scanner
Comment=Scan, convert, compare and archive film negatives — workflow orchestrator for NegPy, darktable, Negative Vibes, minilab and FilmScanKit
Exec=$LAUNCHER %F
Icon=densilume
Terminal=false
StartupNotify=true
StartupWMClass=densilume
Categories=Graphics;Photography;Scanner;
Keywords=film;negative;scan;scanner;tiff;negpy;darktable;minilab;photography;analog;
MimeType=image/tiff;
X-Densilume-Version=$VERSION
DESKTOP_EOF
say "  desktop entry installed"

# --- icon -------------------------------------------------------------------

say "Installing icon to $ICON_FILE ..."
if [ -f "$SRC_ICON" ]; then
    mkdir -p "$ICON_DIR"
    cp "$SRC_ICON" "$ICON_FILE"
    say "  icon installed (themed name: densilume)"
else
    warn "  $SRC_ICON not found — the desktop entry will show a generic icon"
fi

# --- refresh desktop/icon caches (best effort, never fatal) -----------------

if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database "$PREFIX/share/applications" || true
fi
if command -v gtk-update-icon-cache >/dev/null 2>&1 && [ -d "$PREFIX/share/icons/hicolor" ]; then
    gtk-update-icon-cache --force --ignore-theme-index --quiet "$PREFIX/share/icons/hicolor" || true
fi

# --- done -------------------------------------------------------------------

say ""
say "Installation complete:"
say "  application:  $INSTALL_STUDIO"
say "  launcher:     $LAUNCHER"
say "  desktop file: $DESKTOP_ENTRY"
say "  icon:         $ICON_FILE"
say ""
say "Start the app from your applications menu (Densilume Studio)"
say "or by running: densilume"
