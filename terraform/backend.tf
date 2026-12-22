# =============================================================================
# Terraform Remote State Backend — self-hosted S3 object store
#
# Bucket is NOT hardcoded — pass it at init time:
#   Sandbox:    make init                (uses tfstate-sandbox)
#   Production: make init ENV=production (uses tfstate-production)
#
# Or directly:
#   terraform init \
#     -backend-config="bucket=tfstate-sandbox" \
#     -backend-config="access_key=$S3_ACCESS_KEY" \
#     -backend-config="secret_key=$S3_SECRET_KEY" \
#     -backend-config="endpoints={s3=\"$S3_ENDPOINT\"}"
#
# $S3_ENDPOINT is generated into .envrc from the component that provides s3.endpoint; its
# scheme follows that component's tls: setting. With TLS, .envrc also sets AWS_CA_BUNDLE to
# the internal root CA, and the host running Terraform must resolve the store's FQDN (the
# issuing CA refuses IP addresses in certificates).
#
# Locking: use_lockfile writes <key>.tflock with a conditional PUT; a second run fails
# until the first is done. Never force-unlock without checking that no run is active.
#
# Future migration to GitLab HTTP backend:
#   1. terraform state pull > backup.tfstate
#   2. Replace this block with:
#        backend "http" {
#          address        = "https://gitlab.example.com/api/v4/projects/<id>/terraform/state/<name>"
#          lock_address   = ".../lock"
#          unlock_address = ".../lock"
#          username       = "gitlab-token-user"
#          password       = var.gitlab_token
#          lock_method    = "POST"
#          unlock_method  = "DELETE"
#          retry_wait_min = 5
#        }
#   3. terraform init -migrate-state
# =============================================================================

terraform {
  backend "s3" {
    # bucket passed via -backend-config at init time
    key    = "terraform.tfstate"
    region = "us-east-1" # required but arbitrary for a self-hosted store

    # Credentials and endpoint passed via -backend-config or env vars:
    # access_key = $S3_ACCESS_KEY
    # secret_key = $S3_SECRET_KEY
    # endpoints  = { s3 = $S3_ENDPOINT }

    use_lockfile                = true
    use_path_style              = true # required without wildcard DNS
    skip_credentials_validation = true # no AWS STS to validate against
    skip_metadata_api_check     = true
    skip_region_validation      = true
    skip_requesting_account_id  = true
    skip_s3_checksum            = true # not every S3-compatible store supports the newer checksums
  }
}
