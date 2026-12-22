# Sandbox Deployment Guide

Step-by-step walkthrough for deploying a fresh sandbox from scratch.
Services are brought up in dependency order across five phases.

**Prerequisites:** Proxmox cluster (or single node) ready with bridges, storage, and
templates in place — see `docs/guides/cluster-setup.md`. IAM (pool, service account token)
configured — see `docs/proxmox-iam.md`.

---

## 1. Config setup

```bash
cp config/sandbox.yml.example config/sandbox.yml
```

Fill in `config/sandbox.yml`:

| Field | What to set |
|---|---|
| `domain_name` | Internal domain (e.g. `lab.example.com`) |
| `ssh.public_key` | SSH public key from `docs/guides/object-store-setup.md` Step 0 |
| `infrastructure.proxmox.ip` | Proxmox API IP |
| `infrastructure.nodes.*` | Node name → IP for each cluster node |
| `infrastructure.networks.*` | Bridge name, subnet CIDR, gateway |
| `infrastructure.storage.*` | Datastore IDs and LXC template file ID |
| `terraform.pool_id` | Proxmox resource pool name |
| `services.object_store.*` | IP, port, hostname — set `tls: false` for now |
| `services.pki.*` | IPs, CT/VM IDs, hostnames — `enabled: false` |
| `services.dns.*` | IPs, CT IDs, hostnames — `enabled: false` |
| `services.nexus.*` | IP, CT ID, hostname, FQDN — `enabled: false` |
| `infrastructure.dns_server` | Router IP — switch to DNSdist IP after Phase 3 |

**All service `enabled:` fields must be `false` for Phase 1.**

Generate downstream config:

```bash
make configure
```

The generator writes `terraform/sandbox.tfvars`, `ansible/inventory/hosts.yml`,
`ansible/ansible.cfg` (agent-host connection facts from the config `agent:` section),
`.envrc` (with `CHANGE_ME` placeholders; it sources the gitignored `.envrc.local`
for operator-local additions), and `.env.mk`.

Fill in secrets in `.envrc` — these are marked `CHANGE_ME` by the generator:

```
PROXMOX_VE_API_TOKEN    # terraform@pve!claude-sandbox=<uuid>
S3_ROOT_USER            # admin username you choose
S3_ROOT_PASSWORD        # admin password, 16+ characters
```

> `S3_ACCESS_KEY` and `S3_SECRET_KEY` are written into `.envrc` automatically
> by `make bootstrap-state` in Phase 1 — leave them as the `CHANGE_ME` placeholders here.
> Phase-specific secrets (`NEXUS_ADMIN_PASSWORD`, `PDNS_*`, `STEP_CA_*`) can wait
> until the relevant phase.

---

## Phase 1 — Object store + Terraform init

The object store is not a Terraform resource — it is created through the Proxmox API and set up by Ansible.
It must be running before `make init` can initialize the Terraform state backend.

Follow **all steps** in `docs/guides/object-store-setup.md`:

| Step | Action |
|---|---|
| Step 0 | Generate SSH keypair (already done if `ssh.public_key` is set) |
| Step 1 | `make loop-store` creates the LXC |
| Step 2 | Run `make ansible-object_store` |
| Step 3 | Run `make bootstrap-state` — it writes the scoped `S3_ACCESS_KEY` / `S3_SECRET_KEY` directly into `.envrc` (no manual copy) |

Then initialize Terraform and validate the empty plan:

```bash
direnv allow          # reload .envrc with the new keys
make verify-object_store  # behavioral check: unit active, readiness, access refusals
make init
make plan             # expect: 0 resources to add/change/destroy (all enables are false)
```

> A clean empty plan confirms the backend, provider auth, and tfvars are all wired
> correctly before any infra is created.

---

## Phase 2 — Nexus (HTTP)

Fill in `.envrc`:
```
NEXUS_ADMIN_PASSWORD    # admin password you choose
NEXUS_READER_PASSWORD   # read-only account password you choose (used by managed hosts for APT access)
```

Enable Nexus in `config/sandbox.yml`:
```yaml
services:
  nexus:
    enabled: true
```

```bash
make configure
make plan
make apply
```

Nexus LXC is now created on Proxmox with the router as its DNS resolver.

```bash
make ansible-env          # distribute root CA cert (no-op until Phase 4 — safe to run now)
make ansible-nexus        # install + configure Nexus CE; TLS disabled at this phase
```

Verify with `make verify-nexus` (liveness, writable status, docker v2 connector,
every declared repo). Until TLS is on, the Nexus UI is reachable on port 8081 from the MGMT
network. Once `nexus.tls: true` is applied, 8081 listens on loopback only: use HTTPS on 8443.

After verifying, tighten the firewall to block direct internet from the MGMT VLAN
(Nexus becomes the APT proxy for subsequent phases).

---

## Phase 3 — DNS

Generate API keys and fill in `.envrc`:
```bash
openssl rand -hex 32    # run once per key — paste output into .envrc
```
```
PDNS_AUTH_API_KEY       # generated above
PDNS_RECURSOR_API_KEY   # generated above (separate value)
PDNS_DNSDIST_API_KEY    # generated above (separate value)
```

Enable DNS in `config/sandbox.yml`:
```yaml
services:
  dns:
    enabled: true
```

```bash
make configure
make plan
make apply
```

dns-auth and dns-dist LXCs are created, both using the router as their initial DNS.

```bash
make ansible-dns    # deploys the whole dns component in one run: its playbook
                    # imports three plays in order — PowerDNS Auth + Recursor,
                    # zone A records, then DNSdist wired to the Recursor
```

Verify DNS is resolving before switching:
```bash
make verify-dns     # behavioral checks for auth+recursor, DNSdist, and dns-collector
# Or spot-check from the agent host:
sandbox-ssh root@<dns-dist-ip> "dig +short nexus.<domain>"
```

**Switch all managed hosts to DNSdist.** In `config/sandbox.yml`:
```yaml
infrastructure:
  dns_server: "<dns-dist-ip>"   # DNSdist IP
```

```bash
make configure
make plan       # will show dns_servers update on running LXCs (Nexus, dns-auth, dns-dist)
make apply      # Terraform pushes new resolv.conf to all TF-managed LXCs
```

The object store is not Terraform-managed — update its resolver manually or via a targeted
Ansible task before Phase 5 (required for its TLS cert issuance to resolve
`ca.<domain>`).

**One-time: make sure the controller host resolves internal FQDNs.**
Point the controller host's resolver at DNSdist (using whatever resolver
mechanism you manage on that host) — required so `make init` can connect to
the object store by hostname in Phase 5.

---

## Phase 4 — PKI

Fill in `.envrc`:
```
STEP_CA_ROOT_PASSWORD         # protects Root CA private key
STEP_CA_ISSUING_PASSWORD      # protects Issuing CA private key
STEP_CA_LXC_ROOT_PASSWORD     # root account password for Issuing CA LXC
STEP_CA_PROVISIONER_PASSWORD  # JWK provisioner password (used by TLS setup)
```

Enable PKI in `config/sandbox.yml`:
```yaml
services:
  pki:
    enabled: true
```

```bash
make configure
make plan
make apply      # creates issuing-ca LXC and root-ca VM (root-ca starts powered OFF)
```

**Operator step:** Power on the root-ca VM in the Proxmox UI — it is kept offline
at all other times. Only start it for the initial signing step below.

```bash
make ansible-pki    # initialize Root CA, sign Issuing CA CSR, start Issuing CA service
make ansible-env    # distribute root CA cert to all managed hosts
```

**Operator step:** Power off the root-ca VM in the Proxmox UI.

Verify:
```bash
make verify-pki     # step-ca liveness, served /health validated against the
                    # root CA cert, provisioner names, ACME directory URL
# Or spot-check from any managed host:
sandbox-ssh root@<issuing-ca-ip> "step ca health --ca-url https://ca.<domain> --root /etc/step-ca/certs/root_ca.crt"
# expected: ok
```

---

## Phase 5 — TLS upgrade

Enable TLS for the object store and Nexus in `config/sandbox.yml`:
```yaml
services:
  object_store:
    tls: true
  nexus:
    tls: true
```

```bash
make configure
```

> `S3_ENDPOINT` in `.envrc` is FQDN-based when `tls: true`. The controller
> host must resolve it: via DNSdist (resolver switch done in Phase 3), or a hosts-file
> entry on a controller that cannot use it. The cert covers the FQDN only — the issuing
> CA's policy refuses IP SANs — so there is no fallback to the IP. Without resolution
> `make init`, `make plan` and `make ansible-log_server` all fail.

```bash
make ansible-nexus    # first: every other play aborts until Nexus answers on its HTTPS address
make ansible-object_store    # issues TLS cert from Issuing CA, restarts the store on HTTPS
make ansible-log_server  # straight after the store: the collector drops logs until it has the HTTPS endpoint
make init             # re-initialize Terraform backend (endpoint now HTTPS)
make ansible-env      # rewrite APT sources on all managed hosts to the HTTPS Nexus proxy
                      # (the earlier `make configure` already switched nexus_apt_proxy in the
                      #  inventory from http://<ip>:8081 to https://<fqdn>:8443, driven by nexus.tls: true)
```

Final verification:
```bash
make verify-all
```

Expected: a GREEN summary — every enabled component's behavioral verify passes.
(Blocking direct internet from the MGMT VLAN is enforced and confirmed at the
firewall, outside this harness.)
