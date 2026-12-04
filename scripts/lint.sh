#!/usr/bin/env bash
# Run CI's lint exactly as .github/workflows/ci.yml does (issue #146).
#
# Uses ~/.local/bin/ruff (installed by scripts/install_ruff.sh) or any
# ruff on PATH, and warns when that ruff is not the version CI pins.
# Extra arguments are passed to ruff, e.g. --fix.
#
# Usage, from anywhere in the repo:
#
#     scripts/lint.sh
#
# Issue: https://github.com/NRC2021/densilume/issues/146

set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

if [[ -x "${HOME}/.local/bin/ruff" ]]; then
    ruff="${HOME}/.local/bin/ruff"
elif command -v ruff >/dev/null 2>&1; then
    ruff="$(command -v ruff)"
else
    echo "lint.sh: ruff is not installed. Run scripts/install_ruff.sh first." >&2
    exit 2
fi

# CI pins the version in scripts/install_ruff.sh; a different ruff may
# disagree with CI, so say so (the lint still runs).
pinned="$(sed -n 's/^RUFF_VERSION="\(.*\)"$/\1/p' "${repo_root}/scripts/install_ruff.sh")"
found="$("${ruff}" --version | awk '{print $2}')"
if [[ -n "${pinned}" && "${found}" != "${pinned}" ]]; then
    echo "lint.sh: warning: ${ruff} is ruff ${found}, but CI uses ${pinned};" \
         "run scripts/install_ruff.sh to match CI." >&2
fi

cd "${repo_root}"
exec "${ruff}" check --select E9,F401,F821,F823 "$@" studio/ tests/
