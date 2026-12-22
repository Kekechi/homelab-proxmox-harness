#!/usr/bin/env bash
# verify-log-server.sh — Tier-1 behavioral verify for the otelcol-contrib log
# server (syslog receivers -> awss3 object store sink). READ-ONLY apart from one test log line.
set -uo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/../../scripts/verify/lib.sh" "log-server"
source "$(dirname "${BASH_SOURCE[0]}")/../../scripts/s3-client.sh"
GROUP="log_server"
hdr

if ! reachable "$GROUP"; then fail "host $GROUP unreachable over ssh"; verify_summary; fi

# 1. Liveness — the systemd unit is active.
unit="$(rssh "$GROUP" 'systemctl is-active otelcol-contrib' 2>/dev/null)"
assert "otelcol-contrib unit is active" "active" "$unit"

assert_running "$GROUP" otelcol-contrib --version "$(role_default log_server otelcol otelcol_version)"

# 2. Behavioral — the health_check extension endpoint answers 200. otelcol is
#    headless, but its health_check extension (port 13133) is the running
#    daemon's own readiness signal — the pipeline is built and started.
hcode="$(rssh "$GROUP" \
  'curl -s -o /dev/null -w "%{http_code}" http://127.0.0.1:13133' 2>/dev/null)"
assert "otelcol health_check endpoint (13133) returns 200" "200" "$hcode"

# 3. Behavioral — both syslog receivers are actually bound by otelcol (the DNS
#    log path on 1515 and the auth-event path on 1516). A receiver that failed
#    to bind would silently drop all telemetry; the bound socket is the proof.
b1515="$(rssh "$GROUP" \
  'ss -tlnp 2>/dev/null | grep ":1515" | grep -c otelcol' 2>/dev/null)"
b1516="$(rssh "$GROUP" \
  'ss -tlnp 2>/dev/null | grep ":1516" | grep -c otelcol' 2>/dev/null)"
if [[ "${b1515:-0}" -ge 1 ]]; then pass "syslog receiver bound on :1515 (DNS logs)";  else fail "syslog receiver NOT bound on :1515"; fi
if [[ "${b1516:-0}" -ge 1 ]]; then pass "syslog receiver bound on :1516 (auth events)"; else fail "syslog receiver NOT bound on :1516"; fi

# 4. Behavioral — a log line sent to the receiver ends up in the bucket. The collector
#    uploads once per batch timeout, so this waits up to that long plus a minute.
BUCKET="$(rssh "$GROUP" "sed -n 's/.*s3_bucket: \"\(.*\)\"/\1/p' /etc/otelcol-contrib/config.yaml" 2>/dev/null)"
BATCH="$(rssh "$GROUP" "sed -n 's/^    timeout: \"\([0-9]*\)s\"/\1/p' /etc/otelcol-contrib/config.yaml" 2>/dev/null)"
MARK="verify-delivery-$(date +%s)-$RANDOM"
if ! (s3_admin_alias store) 2>/dev/null; then
    fail "log delivery not checked: needs 'rc' and S3_* from .envrc on this machine"
elif [[ -z "$BUCKET" || -z "$BATCH" ]]; then
    fail "log delivery not checked: bucket or batch timeout missing from the live config"
elif ! rssh "$GROUP" "printf '<86>1 %s verify verify - - - %s\\n' \"\$(date -u +%Y-%m-%dT%H:%M:%SZ)\" '$MARK' > /dev/tcp/127.0.0.1/1516" 2>/dev/null; then
    fail "could not send a test line to :1516"
else
    s3_admin_alias store
    info "test line sent; waiting for the next upload (batch timeout ${BATCH}s)"
    if S3_BUCKET="$BUCKET" python3 "$(dirname "${BASH_SOURCE[0]}")/find-log-line.py" "$MARK" $((BATCH + 60)); then
        pass "a test log line reached the bucket (gzip)"
    else
        fail "test log line did not reach bucket ${BUCKET} within $((BATCH + 60))s"
    fi
fi

verify_summary
