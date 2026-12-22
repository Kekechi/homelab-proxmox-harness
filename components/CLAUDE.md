# components/ — one directory owns one service

Authoritative design: `docs/design/component-architecture.md`. A component owns
its vertical slice; the core (terraform/, scripts/genconfig/, Makefile) is
generic and DISCOVERS components — adding a service never touches central files.

## Anatomy

```
components/<name>/
  component.yml            manifest — the single source of truth (below)
  config.example.yml.in    config fragment (assembled into config/*.yml.example
                           by `make examples`; @DOMAIN@/@NETWORK@ placeholders)
  playbook.yml             ansible entrypoint (make ansible-<name>); roles
                           resolve from the adjacent roles/ dir + core roles_path
  roles/<role>/            this component's roles (prefix vars <role>_*)
  verify.sh                Tier-1 behavioral verify — discovered by verify-all
  collect.sh               Tier-2 raw state dump — discovered by collect-all
  upload-artifacts.yml     pinned files for a raw repo — run by `make upload-artifacts`
  bootstrap.sh             kind:none only — out-of-band provisioning entrypoint
```

`components.local/` (gitignored) uses the identical layout for PRIVATE
components — discovered through the same code path; instance values go in
`config/<env>.local.yml` (gitignored, deep-merged). A name or tf_key collision
with a public component is a hard error, never a silent shadow.

## The manifest (component.yml)

See `scripts/genconfig/discovery.py` docstring for the full field reference.
Key rules:

- `instances.<i>.kind`: `vm` | `lxc` (Terraform-managed via the generic
  for_each) or `none` (out-of-TF-graph, provisioned by `bootstrap:`).
- `tf_key` is the Terraform state-address key (`module.vm|lxc["<tf_key>"]`) —
  NEVER change it on an existing instance without a moved{} block; `group` is
  the inventory group. Defaults: component name (single instance) /
  `<component>_<instance>` (multi).
- `resources`/`options` carry sizing and lifecycle defaults; per-env override
  via `services.<name>.resources` in config.
- `config.required` is validated only when the component is enabled
  (`services.<name>.enabled: true`); `config.defaults` fill omitted optionals.

- Any `services.<name>` key not in `required`/`optional`/`defaults` is an error
  at `make configure` — declare a field before using it.

## Where does a value go? (ask in order)

1. **Secret?** → `.envrc`; declare the name in the manifest `env:`.
2. **Needed by another component?** → owner `provides:`, user `consumes:`.
   Never put a provider's value in a consumer's role defaults.
3. **Can differ per env/instance?** → `config/<env>.yml`; default in
   `config.defaults`; map it to the role var in `vars:`.
4. **Otherwise** a constant or computed → the role (`defaults/`, or Jinja).
   Shared by several of the component's roles → a vars-only role (below).

## Self-config — `vars:` maps own config to role vars

```yaml
    vars:
      rustfs_domain: "{fqdn}"           # text, unset optional field → no var at all
      rustfs_tls_enabled: "{tls}"      # a lone reference keeps its type (bool/list/map)
      pdns_recursor_address: "{auth.ip}"  # sibling instance of the SAME component
```

- References: any declared config field, `{ip}`, `{ip_cidr}`, `{domain}`,
  `{scheme}`, `{host}`, `{network_cidr}`, `{<sibling>.<field>}`. `provides:`
  templates also accept `{vars.<name>}`, to export a value the component uses
  itself without deriving it twice.
- No expressions. Pass the facts and compute in the role (e.g. the dnsdist ACL).
- What a value must look like is asserted by the role (e.g. nexus
  `tasks/validate.yml`), never in the generator.
- Results land inline in `hosts.yml`, each with a comment naming its source.

**Vars-only role** (constants shared by a component's roles): a role with only
`defaults/main.yml`, listed in `meta/dependencies` of every role that needs it —
see `components/pki/roles/step_ca/`. Name it after the shared var prefix (the
linter requires vars to carry the role's name). Don't use playbook-adjacent
`group_vars/` or `vars_files`: both silently override generated values.

## Capabilities — dependencies are contracts, never names

- `provides`: what this instance offers (value templates, same engine as `vars:`;
  `value_tls` is used instead when the instance has `tls: true`).
- `consumes`: `var_name → {capability, optional?, many?, unique_by?, priority?, also_set?}`.
  Resolved values land in the instance's inventory group vars. Optional +
  unresolved ⇒ the var DOES NOT EXIST (roles gate on defaults / `is defined`).
- Every enabled instance with an `ip` implicitly provides `dns.record`
  (honouring `dns:`, `dns_name:`, `dns_aliases:`); the dns component consumes
  it `many: true`. Stale zone records are WARNED about by default (prod zones
  carry hand edits); pass `-e dns_records_prune=true` to reconcile by deletion
  — the sandbox rebuild loop does, and private-component teardown should.
- Current capability set: `s3.endpoint`, `ca.url`, `ca.jwk_provisioner`, `apt.source`,
  `apt.repo`, `artifact.repo`, `syslog.target`, `splunk.hec`, `dns.resolver`, `dns.record`.
- When a provider set changes, `make configure` prints the stale-consumer
  re-run list, in the order to run it (re-convergence is computed, not tribal memory).

## Upstream repos — declare what you install from

The component that needs a repo owns its spec; Nexus creates whatever is declared.
Design: `docs/design/apt-repo-capability.md`.

```yaml
      defaults:
        apt_repo:                      # {name, remote_url, distribution, flat (default false)}
          name: apt-proxy-<source>-<distribution>
          remote_url: "https://..."
          distribution: <suite>
        artifact_repo: {name: raw-hosted-<source>}   # filled by upload-artifacts.yml
    vars:
      <role>_apt_repo: "{apt_repo}"    # the role needs url + suite (direct) and name (via Nexus)
    provides:
      - {capability: apt.repo, value: "{apt_repo}"}
      - {capability: artifact.repo, value: "{artifact_repo}"}
```

- Name: `<format>-<type>-<source>[-<distribution>]`. With the distribution in the name, a
  version bump creates a new repo instead of changing a live one.
- Two components may declare the same repo if the specs are identical. A differing spec
  under one name fails `make configure`.
- Env config overrides are for environment facts such as a mirror's `remote_url`; set only
  that key. Don't pin a version there: the spec and the role are versioned together.
- A pinned file goes into its raw repo through `upload-artifacts.yml`, which runs the role's
  `tasks/upload.yml` (see `log_server`): version, filename and checksum stay in the role.
- After adding one, run Nexus before the component. Repos for hosts outside Ansible go in
  `services.nexus.extra_apt_repos` / `extra_artifact_repos`.
- Debian and Smallstep repos already exist: `apt_repo_*` in `all.vars` (`ansible/core.yml`).

## Behavioral extension (three rules)

1. Disjoint ownership needs no seam — files/daemons no public component
   manages are wholly owned by the extending component (its play may target
   `hosts: all`).
2. Touching public-owned surface requires a DECLARED seam (`seam:` in the
   owner's manifest) — daemon-native include dirs preferred (sshd_config.d,
   nginx conf.d, sudoers.d, systemd drop-ins, admin APIs).
3. Templating over another component's managed base file is never allowed.

## Checklist for a new component

1. `mkdir components/<name>` (or `components.local/<name>` for private) with
   `component.yml` + `config.example.yml.in` + `playbook.yml` + `verify.sh`.
2. Add the `services.<name>:` block to `config/<env>.yml` (or `<env>.local.yml`)
   with `enabled: true`.
3. `make configure` → review tfvars/inventory diffs and any re-converge list.
4. `make plan` / `make apply` (sandbox; plan-file rule holds), then
   `make ansible-<name>`, then `make verify-<name>` / `make verify-all`.
5. Public components only: `make examples` and commit the assembled examples.
