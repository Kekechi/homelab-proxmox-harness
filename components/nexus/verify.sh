#!/usr/bin/env bash
# verify-nexus.sh — Tier-1 behavioral verify for Nexus Repository Manager.
# READ-ONLY. Reuses the in-role verify.yml logic (writable status, docker v2,
# repo list) but queried live and reduced to a few critical assertions.
set -uo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/../../scripts/verify/lib.sh" "nexus"
GROUP="nexus"
hdr

if ! reachable "$GROUP"; then fail "host $GROUP unreachable over ssh"; verify_summary; fi

# 1. Liveness — the systemd unit is active.
unit="$(rssh "$GROUP" 'systemctl is-active nexus' 2>/dev/null)"
assert "nexus unit is active" "active" "$unit"

running="$(rssh "$GROUP" 'curl -sI http://127.0.0.1:8081/service/rest/v1/status' 2>/dev/null \
    | sed -n 's|^Server: Nexus/\([^ ]*\).*|\1|p')"
assert "running Nexus is the pinned version" "$(role_default nexus nexus nexus_version)" "$running"

# 2. Behavioral — the writable-status endpoint returns 200 (DB up + accepting
#    writes; this is Nexus's own readiness signal, not just a port being open).
code="$(rssh "$GROUP" \
  'curl -s -o /dev/null -w "%{http_code}" http://127.0.0.1:8081/service/rest/v1/status/writable' 2>/dev/null)"
assert "writable-status endpoint returns 200" "200" "$code"

# 3. Behavioral — the docker registry v2 connector answers (401 = auth-required,
#    which is correct: it proves the connector is bound and serving).
dcode="$(rssh "$GROUP" \
  'curl -s -o /dev/null -w "%{http_code}" http://127.0.0.1:5001/v2/' 2>/dev/null)"
if [[ "$dcode" == "200" || "$dcode" == "401" ]]; then
    pass "docker registry v2 connector serving (HTTP ${dcode})"
else
    fail "docker registry v2 connector not serving (HTTP ${dcode:-<empty>})"
fi

# 4. Behavioral — every repo the inventory asks for (declared by a component, or an
#    extra from config) exists, and the live apt settings match its spec. A missing or
#    wrong repo here is exactly what bricks fresh deploys. Settings need the admin login.
if [[ -z "${NEXUS_ADMIN_PASSWORD:-}" ]]; then
    skip "repository settings: NEXUS_ADMIN_PASSWORD not in env"
else
    REPOS="$(dirname "${BASH_SOURCE[0]}")/repos.py"
    checked=0
    while read -r verdict text; do
        checked=1
        case "$verdict" in PASS) pass "$text" ;; *) fail "$text" ;; esac
    done < <(python3 "$REPOS" request "$INVENTORY_FILE" \
        | rssh "$GROUP" 'curl -s -K -' 2>/dev/null \
        | python3 "$REPOS" verify "$INVENTORY_FILE" 2>&1)
    [[ "$checked" == 1 ]] || fail "repository settings could not be read"
fi

# Nexus turns read-only after 30 days without a successful telemetry upload, so say so early.
if [[ -z "${NEXUS_ADMIN_PASSWORD:-}" ]]; then
    skip "telemetry uploads: NEXUS_ADMIN_PASSWORD not in env"
else
    pw="${NEXUS_ADMIN_PASSWORD//\\/\\\\}"; pw="${pw//\"/\\\"}"
    telemetry="$(printf 'user = "admin:%s"\n' "$pw" \
        | rssh "$GROUP" 'curl -s -K - http://127.0.0.1:8081/service/rest/v1/status/check' 2>/dev/null \
        | python3 -c 'import json,sys; t=json.load(sys.stdin)["Baseline Telemetry"]; print(t["healthy"], t["message"] or t["error"])' 2>/dev/null)"
    case "$telemetry" in
        True*) pass "Nexus reports no telemetry problem (${telemetry#True })" ;;
        *)     fail "Nexus telemetry uploads are failing: ${telemetry#False }" ;;
    esac
fi

# 5. TLS — the nginx front end serves Nexus with a cert that a client trusting
#    only the internal root CA accepts for the configured FQDN (chain, name and
#    expiry), and the renewer that keeps the short-lived cert alive is scheduled.
if [[ "$(cfg services.nexus.tls)" == "True" ]]; then
    fqdn="$(cfg services.nexus.fqdn)"
    tcode="$(rssh "$GROUP" \
      "curl -s -o /dev/null -w '%{http_code}' --cacert /usr/local/share/ca-certificates/internal-root-ca.crt --resolve ${fqdn}:8443:127.0.0.1 https://${fqdn}:8443/service/rest/v1/status" 2>/dev/null)"
    assert "HTTPS front end validates against the internal root CA" "200" "$tcode"
    timer="$(rssh "$GROUP" 'systemctl is-active cert-renewer@nginx.timer' 2>/dev/null)"
    assert "cert renewal timer is active" "active" "$timer"

    # With TLS on, plain HTTP must stay on loopback. The ok marker keeps a failed
    # ssh or ss from reading as "nothing exposed".
    exposed="$(rssh "$GROUP" 'l=$(ss -Hltn) && echo "$l" | awk "\$4 ~ /:(8081|5001)\$/ && \$4 !~ /127\.0\.0\.1/ {print \$4}" && echo ok' 2>/dev/null | xargs)"
    assert "plain-HTTP listeners are loopback only" "ok" "$exposed"
fi

verify_summary
