#!/usr/bin/env bash
# verify.sh — Tier-1 behavioral verify for the object store (Terraform state + log
# archive). READ-ONLY.
set -uo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/../../scripts/verify/lib.sh" "object-store"
GROUP="object_store"
DISK_WARN_PCT=70
hdr

if ! reachable "$GROUP"; then fail "host $GROUP unreachable over ssh"; verify_summary; fi

PORT="$(group_var "$GROUP" rustfs_port)"
FQDN="$(group_var "$GROUP" rustfs_domain)"
IP="$(host_ip "$GROUP")"
scheme="http"; [[ "$(group_var "$GROUP" rustfs_tls_enabled)" == "True" ]] && scheme="https"
BASE="${scheme}://127.0.0.1:${PORT}"
status() { rssh "$GROUP" "curl -sk -o /dev/null -w '%{http_code}' $*" 2>/dev/null; }

assert "rustfs unit is active" "active" "$(rssh "$GROUP" 'systemctl is-active rustfs' 2>/dev/null)"
assert_running "$GROUP" rustfs --version "$(role_default object_store rustfs rustfs_version)"
assert "server runs as its own unprivileged user" "rustfs" \
    "$(rssh "$GROUP" 'ps -o user= -C rustfs | sort -u' 2>/dev/null)"

# Ready = storage writable, IAM loaded, lock service up.
assert "health/ready returns 200" "200" "$(status "${BASE}/health/ready")"

# Upstream's defaults include an open console and well-known credentials.
listeners="$(rssh "$GROUP" "ss -Htlnp | grep rustfs | awk '{print \$4}' | sed 's/.*://' | sort -u | xargs" 2>/dev/null)"
assert "only the S3 port is open" "$PORT" "$listeners"
assert "unsigned request is refused" "403" "$(status "${BASE}/")"
assert "upstream default credentials are refused" "403" \
    "$(status "--aws-sigv4 aws:amz:us-east-1:s3 --user rustfsadmin:rustfsadmin ${BASE}/")"

# Nothing hard-stops runaway logs (design decision 14), so say so before the disk is full.
read -r space inodes < <(rssh "$GROUP" "df --output=pcent,ipcent /data/rustfs | tail -1 | tr -d '%'" 2>/dev/null)
if [[ -z "${space:-}" || -z "${inodes:-}" ]]; then
    fail "could not read disk usage"
elif (( space >= DISK_WARN_PCT || inodes >= DISK_WARN_PCT )); then
    warn "disk is filling up: ${space}% space, ${inodes}% files (warns at ${DISK_WARN_PCT}%)"
else
    pass "disk has room (${space}% space, ${inodes}% files used)"
fi

if [[ "$scheme" == "https" ]]; then
    # A client that trusts only the internal root CA (the probes above use -k).
    code="$(rssh "$GROUP" "curl -s -o /dev/null -w '%{http_code}' \
      --cacert /usr/local/share/ca-certificates/internal-root-ca.crt \
      --resolve ${FQDN}:${PORT}:${IP} https://${FQDN}:${PORT}/health" 2>/dev/null)"
    assert "served cert validates against the internal root CA" "200" "$code"
    assert "cert renewal timer is active" "active" \
        "$(rssh "$GROUP" 'systemctl is-active rustfs-cert-renewer.timer' 2>/dev/null)"
fi

verify_summary
