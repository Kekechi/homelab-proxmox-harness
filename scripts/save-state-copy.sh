#!/usr/bin/env bash
# save-state-copy.sh — keep a dated copy of the Terraform state on this machine.
#
# Bucket versioning does not survive losing the object store itself; these copies do. They
# contain secrets, so they live outside the repo and only the owner can read them. The last
# 30 per environment are kept. A failure warns loudly but never fails the apply.
#
# Usage: bash scripts/save-state-copy.sh [ENV]   (run by `make apply`)
set -uo pipefail
ENV="${1:-sandbox}"
KEEP=30
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DIR="${XDG_STATE_HOME:-$HOME/.local/state}/homelab-tfstate/${ENV}"
umask 077
file="${DIR}/$(date +%Y%m%dT%H%M%S).tfstate"

if mkdir -p "$DIR" && terraform -chdir="${REPO_ROOT}/terraform" state pull > "${file}.part" && [[ -s "${file}.part" ]] \
        && mv "${file}.part" "$file"; then
    echo "State copy saved: ${file}"
    find "$DIR" -maxdepth 1 -name '*.tfstate' -printf '%f\n' | sort -r | tail -n +$((KEEP + 1)) \
        | while read -r old; do rm -f -- "${DIR:?}/${old}"; done
else
    rm -f "${file}.part"
    printf '\n\033[1;33m*** WARNING: the apply succeeded, but NO local state copy was saved (%s).\n*** Fix this, then run: bash scripts/save-state-copy.sh %s\033[0m\n\n' "$DIR" "$ENV" >&2
fi
exit 0
