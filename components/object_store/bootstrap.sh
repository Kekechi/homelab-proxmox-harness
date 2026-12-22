#!/usr/bin/env bash
# =============================================================================
# bootstrap.sh — object store setup for Terraform state (per environment)
#
# Creates the state bucket (versioned, all versions kept) and a key that can use
# only that bucket, then writes the key to .envrc. Safe to re-run: an existing
# key is kept.
#
# Usage: bash components/object_store/bootstrap.sh [ENV]   (default: sandbox)
# Needs: `rc` (the RustFS client) on the controller, and S3_ENDPOINT, S3_ROOT_USER,
#        S3_ROOT_PASSWORD from .envrc.
# =============================================================================
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
ENV="${1:-${ENV:-sandbox}}"
mk() { sed -n "s/^$1[[:space:]]*:=[[:space:]]*//p" "${REPO_ROOT}/.env.mk" 2>/dev/null || true; }
if [[ "$(mk ENV)" != "$ENV" ]]; then
    echo "ERROR: generated files are for '$(mk ENV)', not '${ENV}'. Run: make configure ENV=${ENV}" >&2
    exit 1
fi
BUCKET="$(mk TF_BUCKET)"

# shellcheck source=../../scripts/s3-client.sh
source "${REPO_ROOT}/scripts/s3-client.sh"
s3_admin_alias store

USER_KEY="terraform-${ENV}"
POLICY="terraform-${ENV}-policy"

echo "==> Waiting for the object store at ${S3_ENDPOINT}"
ready=0
for _ in $(seq 1 40); do
    if rc ready store >/dev/null 2>&1; then ready=1; break; fi
    sleep 3
done
[[ "$ready" == 1 ]] || { rc ready store >&2 || true; echo "ERROR: not ready within 2 minutes" >&2; exit 1; }

echo "==> Bucket ${BUCKET} (versioned)"
rc --quiet bucket create --ignore-existing "store/${BUCKET}" >/dev/null
rc --quiet bucket version enable "store/${BUCKET}" >/dev/null

echo "==> Policy ${POLICY}"
# Delete is limited to the lock file: Terraform never deletes the state itself. Reading an
# old state version is deliberately absent; restores use the root credentials.
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
cat > "${WORK}/policy.json" <<EOF
{
  "Version": "2012-10-17",
  "Statement": [
    {"Effect": "Allow", "Action": ["s3:ListBucket"], "Resource": ["arn:aws:s3:::${BUCKET}"]},
    {"Effect": "Allow", "Action": ["s3:GetObject", "s3:PutObject"], "Resource": ["arn:aws:s3:::${BUCKET}/*"]},
    {"Effect": "Allow", "Action": ["s3:DeleteObject"], "Resource": ["arn:aws:s3:::${BUCKET}/*.tflock"]}
  ]
}
EOF
rc --quiet admin policy create store "$POLICY" "${WORK}/policy.json"

# Keep a key this script wrote before, so a re-run does not invalidate other shells.
if [[ "${S3_ACCESS_KEY:-}" != "$USER_KEY" || -z "${S3_SECRET_KEY:-}" || "${S3_SECRET_KEY}" == CHANGE_ME ]]; then
    S3_SECRET_KEY="$(openssl rand -hex 32)"
fi
export S3_SECRET_KEY
echo "==> Scoped key ${USER_KEY}"
rc --quiet admin user add store "$USER_KEY" --secret-from-env S3_SECRET_KEY
rc --quiet admin policy attach store "$POLICY" --user "$USER_KEY"

UPSERT="${REPO_ROOT}/scripts/loop/envrc-upsert.py"
python3 "$UPSERT" "${REPO_ROOT}/.envrc" S3_ACCESS_KEY "$USER_KEY"
python3 "$UPSERT" "${REPO_ROOT}/.envrc" S3_SECRET_KEY "$S3_SECRET_KEY"

echo "Done. S3_ACCESS_KEY and S3_SECRET_KEY are in .envrc (run 'direnv allow' in open shells)."
echo "The key reaches only ${BUCKET}; S3_ROOT_* keeps admin access."
