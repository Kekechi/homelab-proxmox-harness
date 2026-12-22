#!/usr/bin/env bash
# collect.sh — Tier-2 RAW dump for the object store. READ-ONLY.
#
# IAM and bucket settings come from the admin API, so they are read from the controller
# with the root credentials in .envrc. No secret is printed.
set -uo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/../../scripts/collect/lib.sh"
source "$(dirname "${BASH_SOURCE[0]}")/../../scripts/s3-client.sh"
GROUP="object_store"
collect_header "object-store"

if (s3_admin_alias store) >/dev/null 2>&1; then
    s3_admin_alias store
    section "server info (version, capacity)"
    rc admin info cluster store 2>&1 || note "admin info failed"
    section "buckets: versioning, lifecycle, anonymous access"
    for b in $(rc --json bucket list store/ 2>/dev/null | python3 -c 'import json,sys
for i in json.load(sys.stdin)["items"]: print(i["key"].rstrip("/"))'); do
        printf '### bucket: %s\n' "$b"
        rc bucket version info "store/$b" 2>&1
        rc bucket lifecycle rule list "store/$b" 2>&1
        rc bucket anonymous get "store/$b" 2>&1
    done
    section "IAM: users + attached policies"
    rc admin user ls store 2>&1 || note "user list failed"
    section "IAM: repo-defined policy documents (over-broad = smell)"
    for pol in $(rc --json admin policy ls store 2>/dev/null | grep -oE '"[a-z0-9-]+-policy"' | tr -d '"' | sort -u); do
        printf '### policy: %s\n' "$pol"
        rc admin policy info store "$pol" 2>&1
    done
else
    note "no admin access from here (rc missing or .envrc not loaded) — IAM and bucket settings NOT dumped"
fi

if ! reachable "$GROUP"; then note "host $GROUP unreachable over ssh"; exit 0; fi
section "listeners, disk, effective settings (credentials removed)"
rssh "$GROUP" 'ss -tlnp; df -hT /data/rustfs; df -i /data/rustfs;
  grep -vE "ACCESS_KEY|SECRET_KEY" /etc/default/rustfs; systemctl show rustfs -p User -p MemoryCurrent -p NRestarts' 2>/dev/null \
  || note "on-host query failed"
