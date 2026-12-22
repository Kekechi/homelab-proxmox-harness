# shellcheck shell=bash
# =============================================================================
# s3-client.sh — sourced helper: admin access to the object store from the controller
#
# s3_admin_alias <name> — defines client alias <name> from S3_ENDPOINT and the root
# credentials in the environment. The alias lives in an environment variable, so no
# secret reaches a command line or a file.
# =============================================================================
s3_admin_alias() {
    local name="$1" enc_user enc_pass
    : "${S3_ENDPOINT:?not set — run make configure, then source .envrc}"
    : "${S3_ROOT_USER:?not set in .envrc}"
    : "${S3_ROOT_PASSWORD:?not set in .envrc}"
    command -v rc >/dev/null || { echo "ERROR: 'rc' (object store client) not found — see docs/guides/object-store-setup.md" >&2; return 1; }
    enc_user="$(python3 -c 'import os,urllib.parse as u;print(u.quote(os.environ["S3_ROOT_USER"],safe=""))')"
    enc_pass="$(python3 -c 'import os,urllib.parse as u;print(u.quote(os.environ["S3_ROOT_PASSWORD"],safe=""))')"
    export "RC_HOST_${name}=${S3_ENDPOINT%%://*}://${enc_user}:${enc_pass}@${S3_ENDPOINT#*://}"
    # Over HTTPS the client must trust the internal root CA.
    if [[ "$S3_ENDPOINT" == https://* && -n "${AWS_CA_BUNDLE:-}" ]]; then
        export SSL_CERT_FILE="$AWS_CA_BUNDLE"
    fi
}
