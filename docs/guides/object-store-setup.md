# Object Store Setup

The object store (component `object_store`, software: RustFS) runs as an LXC container on
Proxmox. It holds the Terraform remote state and the log archive. The controller (agent) host
reaches it directly over SSH and HTTP(S). Why this software, and how it is hardened:
`docs/design/object-store.md`.

Each environment has its own instance on its own VNet. **Run this entire setup process
once per environment**, pointing at that environment's host.

---

## Step 0 — Generate SSH keypair (controller host, one-time)

Generate an SSH keypair on the controller (agent) host; the public key is injected
into the object store LXC at create time (via cloud-init in Step 1). Use a comment that
names the environment so the key is identifiable — substitute the env name literally.

```bash
# On the controller host (replace <ENV> with sandbox/production)
ssh-keygen -t ed25519 -C "claude-<ENV>" -f ~/.ssh/id_ed25519 -N ""
cat ~/.ssh/id_ed25519.pub  # Copy this into config/<ENV>.yml (ssh.public_key)
```

The private key lives wherever `agent.ssh_private_key` in `config/<ENV>.yml` points
(default `~/.ssh/id_ed25519`) — `make configure` writes that path into the generated
`ansible/ansible.cfg`, so Ansible and manual SSH use the same key.

Update `config/<ENV>.yml` with the public key and regenerate:
```bash
# Set ssh.public_key in config/<ENV>.yml, then:
make configure ENV=<ENV>
```

---

## Step 1 — Create the object store LXC (controller host, API + cloud-init)

The object store is outside the Terraform graph (it holds the TF state bucket — bootstrap
paradox), so it is created with a direct Proxmox API call and cloud-init, then
provisioned by Ansible. With `ssh.public_key` set in `config/<ENV>.yml` and
`make configure` run, create the LXC:

```bash
make loop-store                       # sandbox (default)
make loop-store ENV=production        # production
# or directly:
bash scripts/loop/recreate-store.sh <ENV>
```

This creates an unprivileged LXC (nesting enabled; size from the manifest, 50 GB disk
by default, or `resources:` in the config) on the node and
network from `config/<ENV>.yml`, injects the public key via cloud-init, starts
it, and blocks until sshd is reachable. Verify from the controller host (replace
`<STORE_HOST>` with the IP from `config/<ENV>.yml`):

```bash
sandbox-ssh -i ~/.ssh/id_ed25519 \
    -o StrictHostKeyChecking=accept-new \
    root@<STORE_HOST> hostname
```

`sandbox-ssh` is an agent-host alias for plain `ssh` — it exists only to satisfy
Claude Code's Bash permission rules for `ssh`. When running these steps by hand
as the operator, plain `ssh` is equivalent.

<details>
<summary>Legacy fallback — manual SSH bootstrap via the Proxmox node shell</summary>

If the API create path is unavailable, prepare a blank LXC manually. Run these in
the **Proxmox node shell** (not the LXC console). Replace `<VM_ID>` with the LXC's
ID and `<PUBLIC_KEY>` with the key from Step 0.

```bash
pct exec <VM_ID> -- apt-get update
pct exec <VM_ID> -- apt-get install -y openssh-server
pct exec <VM_ID> -- mkdir -p /root/.ssh
pct exec <VM_ID> -- chmod 700 /root/.ssh
pct exec <VM_ID> -- bash -c 'echo "<PUBLIC_KEY>" > /root/.ssh/authorized_keys'
pct exec <VM_ID> -- chmod 600 /root/.ssh/authorized_keys
pct exec <VM_ID> -- systemctl enable ssh
pct exec <VM_ID> -- systemctl start ssh
```
</details>

---

## Step 2 — Install the server via Ansible

The root credentials are read at playbook runtime from `.envrc`. Set them before running; the
deploy refuses to start without them, with a password under 16 characters, or with the
upstream defaults:

```bash
export S3_ROOT_USER="<your-admin-name>"
export S3_ROOT_PASSWORD="<openssl rand -hex 32>"
```

`S3_ENDPOINT` is generated into `.envrc` by `make configure` (do not hand-set it). Its scheme
follows `services.object_store.tls` in `config/<ENV>.yml`.

**TLS:** start with `tls: false`. The certificate comes from the internal CA, which does not
exist yet on a cold start. Switch to `true` once the PKI is up (deployment guide, Phase 5).
Then `S3_ENDPOINT` uses the service FQDN, so `fqdn` is required and the controller must
resolve it. `make configure` also emits `AWS_CA_BUNDLE`, so Terraform trusts the internal CA.
Renewed certificates are picked up without a restart.

```bash
make ansible-object_store
make verify-object_store
```

The role installs a pinned, checksum-verified release (`rustfs_version` and its checksum in
the role defaults). **Updates:** check upstream releases and security advisories at least
monthly; bump version and checksum, test in sandbox, then production.

---

## Step 3 — Create the state bucket and its key

The controller needs `rc`, the RustFS client: take a pinned release from the `rustfs/cli`
GitHub releases, check its checksum, and put it in your own bin directory (tested: 0.1.40).
The log server playbook uses it too.

```bash
make bootstrap-state                  # sandbox (default)
make bootstrap-state ENV=production
```

This creates the versioned bucket `tfstate-<ENV>` and the key `terraform-<ENV>`, which can list
that bucket, read and write its objects, and delete only lock files. The key goes straight into
`.envrc` as `S3_ACCESS_KEY` / `S3_SECRET_KEY`; the secret is not printed. Re-running is safe and
keeps the existing key. Run `direnv allow` in open shells.

Then initialize Terraform:
```bash
make init ENV=<ENV> && make plan ENV=<ENV>
```

---

## Restoring an older state

Every state version is kept in the bucket. The scoped key cannot read old versions, so this
uses the root credentials. Make sure no Terraform run is active.

```bash
source .envrc && source scripts/s3-client.sh && s3_admin_alias store
rc bucket version list store/tfstate-<ENV>/terraform.tfstate
rc object show --version-id <VERSION_ID> store/tfstate-<ENV>/terraform.tfstate > old.tfstate
rc object copy ./old.tfstate store/tfstate-<ENV>/terraform.tfstate
rm old.tfstate && make plan ENV=<ENV>
```

If the store itself is lost, `make apply` has also saved dated copies (last 30, owner-only) on
the machine that ran it, under `~/.local/state/homelab-tfstate/<ENV>/`. Rebuild the store, then
copy the newest one in as above.

---

## Future Migration to GitLab HTTP Backend

When ready to adopt GitLab:

1. Pull current state: `terraform state pull > backup.tfstate`
2. Replace the `backend "s3"` block in `backend.tf` with:
   ```hcl
   backend "http" {
     address        = "https://<gitlab>/api/v4/projects/<id>/terraform/state/<env>"
     lock_address   = "https://<gitlab>/api/v4/projects/<id>/terraform/state/<env>/lock"
     unlock_address = "https://<gitlab>/api/v4/projects/<id>/terraform/state/<env>/lock"
     username       = "terraform"
     password       = var.gitlab_token
     lock_method    = "POST"
     unlock_method  = "DELETE"
     retry_wait_min = 5
   }
   ```
3. Run `terraform init -migrate-state`
4. Verify: `terraform state list`

No module or variable changes required.
