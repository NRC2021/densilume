#!/usr/bin/env bash
# Install the pinned Ruff linter user-locally (issue #146).
#
# The project host forbids pip and sudo (AGENTS.md hard constraints), so
# this fetches Ruff's standalone release binary instead, checks it
# against a pinned SHA-256, and installs it under ~/.local only:
#
#   ~/.local/opt/lumenosity-dev/ruff-<version>/ruff  (the binary)
#   ~/.local/bin/ruff                                 (a symlink to it)
#
# Before the app was renamed (#420) the binary went to
# ~/.local/opt/densilume-dev/ instead. A pinned binary already there keeps
# working: it is used as it is and nothing is downloaded or moved.
#
# Idempotent: re-running with the pinned version already installed does
# nothing. A download whose checksum does not match is refused and
# nothing is installed. Ruff is a development tool only (MIT licence);
# the app never ships or runs it (docs/LEGAL_COMPLIANCE.md).
#
# Keep RUFF_VERSION in step with .github/workflows/ci.yml.
#
# Usage, from the repo root:
#
#     scripts/install_ruff.sh
#
# Issue: https://github.com/NRC2021/densilume/issues/146

set -euo pipefail

RUFF_VERSION="0.17.6"
ASSET="ruff-x86_64-unknown-linux-gnu.tar.gz"
# SHA-256 of the release asset above, from the GitHub release metadata.
ASSET_SHA256="94b33791f48cd54ab35ad673a443a5c001d3e6d87effeaba9899070b700d45f3"
URL="https://github.com/astral-sh/ruff/releases/download/${RUFF_VERSION}/${ASSET}"

PREFIX="${HOME}/.local/opt/lumenosity-dev/ruff-${RUFF_VERSION}"
# Where the binary went before the rename (#420): still used when present.
OLD_PREFIX="${HOME}/.local/opt/densilume-dev/ruff-${RUFF_VERSION}"
BIN_DIR="${HOME}/.local/bin"
LINK="${BIN_DIR}/ruff"

if [[ "$(uname -s)-$(uname -m)" != "Linux-x86_64" ]]; then
    echo "install_ruff.sh: only Linux x86_64 is pinned; got $(uname -s)-$(uname -m)" >&2
    exit 1
fi

for installed in "${PREFIX}" "${OLD_PREFIX}"; do
    if [[ -x "${installed}/ruff" ]] && "${installed}/ruff" --version | grep -qx "ruff ${RUFF_VERSION}"; then
        mkdir -p "${BIN_DIR}"
        ln -sfn "${installed}/ruff" "${LINK}"
        echo "ruff ${RUFF_VERSION} is already installed at ${LINK} (-> ${installed}/ruff)"
        exit 0
    fi
done

workdir="$(mktemp -d)"
trap 'rm -rf "${workdir}"' EXIT

echo "Downloading ${URL}"
curl --fail --location --silent --show-error --output "${workdir}/${ASSET}" "${URL}"

actual="$(sha256sum "${workdir}/${ASSET}" | cut -d' ' -f1)"
if [[ "${actual}" != "${ASSET_SHA256}" ]]; then
    echo "install_ruff.sh: checksum mismatch for ${ASSET}" >&2
    echo "  expected ${ASSET_SHA256}" >&2
    echo "  got      ${actual}" >&2
    echo "Nothing was installed." >&2
    exit 1
fi

mkdir -p "${workdir}/unpacked"
tar -xzf "${workdir}/${ASSET}" -C "${workdir}/unpacked"
binary="$(find "${workdir}/unpacked" -type f -name ruff | head -n 1)"
if [[ -z "${binary}" ]]; then
    echo "install_ruff.sh: no ruff binary inside ${ASSET}" >&2
    exit 1
fi

mkdir -p "${PREFIX}" "${BIN_DIR}"
install -m 0755 "${binary}" "${PREFIX}/ruff"
ln -sfn "${PREFIX}/ruff" "${LINK}"
echo "Installed $("${LINK}" --version) at ${LINK}"
