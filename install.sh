#!/bin/bash
# Lumenosity — user-local installer (GitHub issue #6).
#
# Installs the application without sudo, entirely under $HOME:
#   - studio/ package   -> ~/.local/share/lumenosity/studio/
#   - desktop launcher  -> ~/.local/bin/lumenosity
#   - .desktop entry    -> ~/.local/share/applications/io.github.nrc2021.Lumenosity.desktop
#     (named after the app id to come, as Flatpak requires: ADR-0013)
#   - hicolor icon      -> ~/.local/share/icons/hicolor/256x256/apps/lumenosity.png
#
# Installs from before the rename (#172, #419) wrote ~/.local/bin/densilume,
# densilume.desktop and densilume.png. Each one is removed only when an
# earlier install.sh wrote it; a file of the user's own under one of those
# names is left in place and named. File-type defaults in mimeapps.list
# that name densilume.desktop move to io.github.nrc2021.Lumenosity.desktop. There is no
# densilume alias.
#
# Installs from before #420 put the program in ~/.local/share/densilume/.
# That program copy is removed once the new one is in place, but nothing
# else there: the archive (archive.db and the files SQLite keeps beside
# it) is never touched (the app copies it to ~/.local/share/lumenosity/
# on its first start), and the folder goes only when it is empty.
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
# is replaced: everything else in ~/.local/share/lumenosity/ (the archive
# of projects, rolls, ratings and tags, archive.db and its -wal/-shm
# files, issue #114) is kept, as user settings are.
#
# Part of the Lumenosity project (GPL-3.0).

set -euo pipefail

# --- locations -------------------------------------------------------------

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SRC_STUDIO="$REPO_DIR/studio"
SRC_ICON="$REPO_DIR/docs/icon.png"

PREFIX="$HOME/.local"
INSTALL_ROOT="$PREFIX/share/lumenosity"
INSTALL_STUDIO="$INSTALL_ROOT/studio"
# Where installs from before #420 put the program (and the archive).
OLD_INSTALL_ROOT="$PREFIX/share/densilume"
LAUNCHER="$PREFIX/bin/lumenosity"
DESKTOP_ENTRY="$PREFIX/share/applications/io.github.nrc2021.Lumenosity.desktop"
ICON_DIR="$PREFIX/share/icons/hicolor/256x256/apps"
ICON_FILE="$ICON_DIR/lumenosity.png"
# What an install from before the rename left (#419): removed below, but
# only the files an earlier install.sh wrote.
OLD_LAUNCHER="$PREFIX/bin/densilume"
OLD_DESKTOP_ENTRY="$PREFIX/share/applications/densilume.desktop"
OLD_ICON_FILE="$ICON_DIR/densilume.png"
# The file-type defaults that may still name the old entry: the current
# file and the deprecated one.
MIMEAPPS_FILES=(
    "${XDG_CONFIG_HOME:-$HOME/.config}/mimeapps.list"
    "$PREFIX/share/applications/mimeapps.list"
)

# --- message helpers -------------------------------------------------------

say()  { printf '%s\n' "$*"; }
warn() { printf 'WARNING: %s\n' "$*" >&2; }
die()  { printf 'ERROR: %s\n' "$*" >&2; exit 1; }

# --- sanity: the source tree must be present -------------------------------

[ -d "$SRC_STUDIO" ] || die "studio/ not found next to install.sh (run from the repository checkout)"

# The one place the version is typed (issue #388).
VERSION="$(sed -n 's/^VERSION = "\([^"]*\)"$/\1/p' "$REPO_DIR/studio/version.py")"
[ -n "$VERSION" ] || die "could not read the version from studio/version.py"

say "Lumenosity — installation"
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
# -L too: when the installed studio was a link whose target had gone, it
# was moved here like any copy, and -e alone is false for such a link.
if { [ -e "$OLD_STUDIO" ] || [ -L "$OLD_STUDIO" ]; } && ! rm -rf "$OLD_STUDIO"; then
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
# Lumenosity — desktop launcher (installed copy)
# Part of the Lumenosity project (GPL-3.0)
# Generated by install.sh — re-run install.sh to update; do not edit.

APP_ROOT="$HOME/.local/share/lumenosity"
STUDIO_DIR="$APP_ROOT/studio"

if [ ! -d "$STUDIO_DIR" ]; then
    echo "Error: Lumenosity not installed at $APP_ROOT" >&2
    notify-send "Lumenosity" "Application files not found at $APP_ROOT" -i dialog-error 2>/dev/null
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
Name=Lumenosity
GenericName=Film Scanner
Comment=Scan, convert, compare and archive film negatives — workflow orchestrator for NegPy, darktable, Negative Vibes, minilab and FilmScanKit
Exec=$LAUNCHER %F
Icon=lumenosity
Terminal=false
StartupNotify=true
StartupWMClass=io.github.nrc2021.Lumenosity
Categories=Graphics;Photography;Scanner;
Keywords=film;negative;scan;scanner;tiff;negpy;darktable;minilab;photography;analog;
MimeType=image/tiff;
X-Lumenosity-Version=$VERSION
DESKTOP_EOF
say "  desktop entry installed"

# --- icon -------------------------------------------------------------------

say "Installing icon to $ICON_FILE ..."
if [ -f "$SRC_ICON" ]; then
    mkdir -p "$ICON_DIR"
    cp "$SRC_ICON" "$ICON_FILE"
    say "  icon installed (themed name: lumenosity)"
else
    warn "  $SRC_ICON not found — the desktop entry will show a generic icon"
fi

# --- remove what an install from before the rename left (#419) --------------
# Only now that the new launcher, entry and icon are in place, so an
# install that fails above leaves the old command working. Without this
# the menu would show the app twice and the old command would still
# start it. An old file goes only when it is ours:
#   - the launcher, when it says "Generated by install.sh" (every
#     launcher install.sh has written since 2026-11-29);
#   - the menu entry, when it has the version key install.sh writes
#     (since 2026-11-30), matched case-insensitively;
#   - the icon, when the launcher or the entry was ours, or when it is
#     byte-identical to docs/icon.png.
# A symbolic link is never ours: install.sh only ever wrote plain files.
# Anything else under those names is the user's own: it stays, and a line
# names it. A file that cannot be removed is a warning, not a failure.

old_heading_shown=0
old_heading() {
    if [ "$old_heading_shown" -eq 0 ]; then
        say "Checking what an earlier install left under the old name (densilume) ..."
        old_heading_shown=1
    fi
}
old_present() { [ -e "$1" ] || [ -L "$1" ]; }
old_plain_file() { [ -f "$1" ] && [ ! -L "$1" ]; }
old_remove() {
    if rm -f "$1"; then
        say "  removed $1"
        return 0
    fi
    warn "  could not remove $1 (delete it by hand)"
    return 1
}
old_keep() { say "  left $1 in place: $2"; }

old_launcher_ours=0
old_entry_ours=0
old_entry_removed=0
if old_present "$OLD_LAUNCHER"; then
    old_heading
    if old_plain_file "$OLD_LAUNCHER" && grep -qF 'Generated by install.sh' "$OLD_LAUNCHER" 2>/dev/null; then
        old_launcher_ours=1
        old_remove "$OLD_LAUNCHER" || true
    else
        old_keep "$OLD_LAUNCHER" "install.sh did not write it"
    fi
fi
if old_present "$OLD_DESKTOP_ENTRY"; then
    old_heading
    if old_plain_file "$OLD_DESKTOP_ENTRY" && grep -qi '^x-densilume-version=' "$OLD_DESKTOP_ENTRY" 2>/dev/null; then
        old_entry_ours=1
        old_remove "$OLD_DESKTOP_ENTRY" && old_entry_removed=1
    else
        old_keep "$OLD_DESKTOP_ENTRY" "install.sh did not write it"
    fi
fi
if old_present "$OLD_ICON_FILE"; then
    old_heading
    if old_plain_file "$OLD_ICON_FILE" && {
        [ "$old_launcher_ours" -eq 1 ] || [ "$old_entry_ours" -eq 1 ] ||
            cmp -s "$OLD_ICON_FILE" "$SRC_ICON"
    }; then
        old_remove "$OLD_ICON_FILE" || true
    else
        old_keep "$OLD_ICON_FILE" "it is not the icon install.sh installed"
    fi
fi

# --- remove the program copy from before #420 ------------------------------
# Only now that the new copy and the launcher that starts it are in place.
# Only the program goes: studio/ and the .studio.new/.studio.old an
# interrupted update can leave beside it (#390). archive.db and the files
# SQLite keeps beside it, and anything else in that folder, are never
# touched; the folder itself goes only when nothing is left in it. A
# program copy that cannot be removed is a warning, not a failure.

if [ -d "$OLD_INSTALL_ROOT" ] && [ ! -L "$OLD_INSTALL_ROOT" ]; then
    say "Checking the program folder from before the rename ($OLD_INSTALL_ROOT) ..."
    for old_program in "$OLD_INSTALL_ROOT/studio" "$OLD_INSTALL_ROOT/.studio.new" "$OLD_INSTALL_ROOT/.studio.old"; do
        if [ -e "$old_program" ] || [ -L "$old_program" ]; then
            if rm -rf "$old_program"; then
                say "  removed $old_program (the program copy from before the rename)"
            else
                warn "  could not remove $old_program (the program copy from before the rename; delete it by hand)"
            fi
        fi
    done
    if rmdir "$OLD_INSTALL_ROOT" 2>/dev/null; then
        say "  removed the empty folder $OLD_INSTALL_ROOT"
    else
        say "  left $OLD_INSTALL_ROOT in place: it still holds your archive or other files of yours"
    fi
fi

# --- carry Open With defaults over to the new entry (#419) -----------------
# mimeapps.list names the entry that opens a file type by default
# ([Default Applications]) or offers it under Open With ([Added
# Associations]). Every whole densilume.desktop item in those two groups
# becomes io.github.nrc2021.Lumenosity.desktop; nothing else changes. A file without one is
# not written at all (same bytes, same modification time) and a missing
# file is not created. The write is atomic and keeps the file's mode.
# Skipped while the old entry is still there (the user's own file).
# Never fatal: a failure is a warning.

mime_changed=0
if old_present "$OLD_DESKTOP_ENTRY"; then
    say "Left the Open With defaults that name densilume.desktop: that entry is still there."
elif mime_report="$(python3 - "${MIMEAPPS_FILES[@]}" <<'MIMEAPPS_EOF'
import os
import stat
import sys
import tempfile

OLD = "densilume.desktop"
NEW = "io.github.nrc2021.Lumenosity.desktop"
GROUPS = ("[Default Applications]", "[Added Associations]")


def carried_over(text):
    """``text`` with OLD swapped for NEW in GROUPS, and what changed."""
    out, changes, group = [], [], None
    for line in text.splitlines(keepends=True):
        body = line.rstrip("\r\n")
        stripped = body.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            group = stripped
        elif group in GROUPS and "=" in body and not stripped.startswith("#"):
            key, _, value = body.partition("=")
            items = value.split(";")
            if any(item.strip() == OLD for item in items):
                present = {item.strip() for item in items}
                kept = []
                for item in items:
                    if item.strip() != OLD:
                        kept.append(item)
                    elif NEW not in present:
                        kept.append(item.replace(OLD, NEW))
                        present.add(NEW)
                line = key + "=" + ";".join(kept) + line[len(body):]
                changes.append(f"{group} {key.strip()}")
        out.append(line)
    return "".join(out), changes


failed = False
for path in sys.argv[1:]:
    try:
        target = os.path.realpath(path)
        try:
            with open(target, "rb") as handle:
                data = handle.read()
        except FileNotFoundError:
            continue
        text = data.decode("utf-8", "surrogateescape")
        new_text, changes = carried_over(text)
        if not changes:
            continue
        mode = stat.S_IMODE(os.stat(target).st_mode)
        fd, tmp = tempfile.mkstemp(
            prefix=".mimeapps.list.", suffix=".tmp", dir=os.path.dirname(target)
        )
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(new_text.encode("utf-8", "surrogateescape"))
                handle.flush()
                os.fsync(handle.fileno())
            os.chmod(tmp, mode)
            os.replace(tmp, target)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
        print(f"  {path}: {OLD} -> {NEW} in")
        for change in changes:
            print(f"    {change}")
    except Exception as exc:  # never fatal for the install
        print(f"WARNING:   could not update {path}: {exc}", file=sys.stderr)
        failed = True
sys.exit(1 if failed else 0)
MIMEAPPS_EOF
)"; then
    if [ -n "$mime_report" ]; then
        say "Moved the Open With defaults to the new menu entry:"
        say "$mime_report"
        mime_changed=1
    fi
else
    [ -n "${mime_report:-}" ] && say "$mime_report"
    warn "  the Open With defaults were not all moved (see above); set them again in the file manager if needed"
fi
if [ "$old_entry_removed" -eq 1 ] || [ "$mime_changed" -eq 1 ]; then
    say "A dock or favourites shortcut to the old menu entry has to be pinned again."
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
say "Start the app from your applications menu (Lumenosity)"
say "or by running: lumenosity"
