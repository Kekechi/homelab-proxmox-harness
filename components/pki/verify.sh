#!/usr/bin/env bash
# verify-issuing-ca.sh — Tier-1 behavioral verify for the step-ca issuing CA.
# READ-ONLY. Does NOT modify the CA, its provisioners, or any trust config.
set -uo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/../../scripts/verify/lib.sh" "issuing-ca"
GROUP="pki_issuing_ca"
hdr

if ! reachable "$GROUP"; then fail "host $GROUP unreachable over ssh"; verify_summary; fi

# 1. Liveness — the systemd unit is active.
unit="$(rssh "$GROUP" 'systemctl is-active step-ca' 2>/dev/null)"
assert "step-ca unit is active" "active" "$unit"

# 2. Behavioral — the served /health endpoint reports ok, validated against the
#    real root CA (proves TLS termination + cert chain, not just a socket).
health="$(rssh "$GROUP" \
  "curl -s --resolve ca.${DOMAIN}:443:127.0.0.1 https://ca.${DOMAIN}/health \
     --cacert /etc/step-ca/certs/root_ca.crt 2>/dev/null" 2>/dev/null)"
if [[ "$health" == *'"status":"ok"'* || "$health" == *'"status": "ok"'* ]]; then
    pass "served /health reports ok (validated against root CA)"
else
    fail "served /health not ok (got: ${health:-<empty>})"
fi

# 3. Behavioral — provisioner names, a decided contract
#    (docs/design/acme-provisioner-naming.md). Extra provisioners are not gated;
#    whether the set is right is a Tier-2 judgment.
prov="$(rssh "$GROUP" \
  "step ca provisioner list --ca-url https://ca.${DOMAIN} \
     --root /etc/step-ca/certs/root_ca.crt 2>/dev/null" 2>/dev/null)"
if [[ -n "$prov" ]]; then
    pass "provisioner list reachable from running CA"
else
    fail "provisioner list NOT reachable (step ca provisioner list returned empty)"
fi
# The configured name is read from the inventory, the same value init and the
# consumers use, so this catches a CA built under an older name.
jwk_want="$(group_var "$GROUP" step_ca_issuing_jwk_provisioner)"
jwk_live="$(python3 -c 'import json,sys
print(" ".join(p["name"] for p in json.load(sys.stdin) if p["type"]=="JWK"))' <<<"$prov" 2>/dev/null)"
if [[ -n "$jwk_want" && " $jwk_live " == *" $jwk_want "* ]]; then
    pass "JWK provisioner carries the configured name (got: ${jwk_want})"
else
    fail "JWK provisioner name (configured: ${jwk_want:-<empty>}, live: ${jwk_live:-<none>})"
fi

# 4. Behavioral — the directory URL external ACME clients depend on. "acme" is
#    step's own default, not configuration, hence a constant here.
ACME_PROVISIONER="acme"
acme_dir="$(rssh "$GROUP" \
  "curl -s --resolve ca.${DOMAIN}:443:127.0.0.1 \
     https://ca.${DOMAIN}/acme/${ACME_PROVISIONER}/directory \
     --cacert /etc/step-ca/certs/root_ca.crt 2>/dev/null" 2>/dev/null)"
if [[ "$acme_dir" == *'"newNonce"'* ]]; then
    pass "ACME directory served at /acme/${ACME_PROVISIONER}/directory"
else
    fail "no ACME directory at /acme/${ACME_PROVISIONER}/directory (got: ${acme_dir:-<empty>})"
fi

verify_summary
