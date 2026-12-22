# ansible/ — shared configuration core

Progressive-disclosure guide for agents working under `ansible/`. Since the
component refactor, per-service roles/playbooks live in `components/<name>/` —
this directory holds only the SHARED core. The inventory and ansible.cfg are
**generated** — never hand-edit them.

## Layout

```
ansible.cfg              GENERATED — agent-host facts from config agent: section
core.yml                 what the shared roles need (base apt repo specs, consumed
                         capabilities) — same keys as a component manifest → all.vars
inventory/
  hosts.yml              GENERATED — enabled components only; DO NOT EDIT
  group_vars/
    all/                 secrets template only (vault.yml.example) — role vars
                         are inline in hosts.yml; files here would override them
roles/
  common                 base packages, apt source selection, CA trust,
                         /etc/hosts mesh, auth-log forwarding (first on every host)
  step_client            cert client + renewal for any host that serves TLS
playbooks/site.yml       common baseline for all hosts
```

Per-service roles and playbooks: `components/<name>/roles/` and
`components/<name>/playbook.yml` (run via `make ansible-<name>`).

## How to add a host

Hosts are **not** added here. For a new service, create a component
(`components/<name>/component.yml` + config fragment) and add its block to
`config/<env>.yml`; for an ad-hoc box, use the config's `hosts:` section. Then
`make configure` — the generator derives the group, `ansible_host`, and group
vars (each with a comment naming where its value is set). Editing `inventory/hosts.yml` is
prohibited — it is overwritten on the next run.

## How to add a role

1. Component-owned role: `components/<name>/roles/<role>/` with the standard
   `tasks/`, `defaults/`, `handlers/`, `templates/` layout — it resolves
   adjacent to the component's playbook. Only genuinely shared roles go in
   `ansible/roles/`. Prefix every role-owned variable with the role name
   (`<role>_*`) so it can't collide with or shadow shared `all.vars`.
2. The component's `playbook.yml` is its entrypoint; deps on other components
   go through capability consumes/provides in `component.yml`, never by name.
3. Research the target tool's **native** patterns — don't copy another role's
   structure blindly; adjacent roles are reference points, not templates.

## Convention: apt via the caching proxy

`common` selects apt sources by **probing the proxy's reachability**, not merely
whether one is configured:

- A shared, un-prefixed `nexus_apt_proxy` (base URL) is emitted into `all.vars`
  by the generator. Roles build per-repo URLs from it and the repo's spec
  (`{{ nexus_apt_proxy }}/repository/{{ <spec>.name }}/`), and use the same spec's
  `remote_url` when the proxy is not up. Never write a repo name or upstream URL in a
  role: the spec lives in the component's manifest, or `core.yml` for the shared roles
  (`components/CLAUDE.md`, "Upstream repos").
- `common` probes the proxy's status endpoint with retries. If reachable it
  deploys proxied DEB822 sources + read-only credentials (looked up from the
  environment) and removes upstream/default sources; if unreachable it falls
  back to the upstream mirror.
- `nexus_fallback` (also a shared `all.vars` var, default **`fail`**) decides
  what an *unreachable-but-configured* proxy means: `fail` aborts with a clear
  message (correct in a firewalled steady state, where there is no usable
  upstream); cold-bootstrap tooling overrides `-e nexus_fallback=upstream`
  because the proxy doesn't exist yet at the first phase. The task layer guards
  with `| default('fail')` as the fail-safe floor. See
  `docs/design/apt-fallback-policy.md`.
- Both `nexus_apt_proxy` and `nexus_fallback` live in `all.vars`, never a role
  default (a role default would mis-prefix and shadow the shared value).

## Convention: internal cert issuance

A two-tier internal CA issues all service certs. The pattern:

- The **offline root** signs the **online issuing CA**; everything else gets
  certs from the issuing CA. `step_client` installs the cert client + automated
  renewal on any host that serves TLS.
- CA trust is bootstrapped by `common` **before** any HTTPS apt runs: it copies
  the root cert into the system trust store and flushes handlers, so the HTTPS
  chain to the caching proxy validates. On a cold start (no root cert on the
  controller yet) it skips trust setup and apt falls back to the upstream
  mirror.
- Services resolve `ca.<domain>` (and other internal FQDNs) via the
  generator-emitted `/etc/hosts` mesh (`common_internal_hosts`), so TLS works
  before the internal DNS server exists. CA URLs are domain-based
  (`https://ca.<domain>`), never IP-based — the CA cert carries only DNS SANs.

## Convention: env-var secret lookups

Secrets are **never** in config YAML, role defaults, or the inventory. They live
only in `.envrc` (generated with `CHANGE_ME` placeholders the operator fills).
Roles read them at runtime via `lookup('env', 'VAR_NAME')` and guard on
non-empty before acting (e.g. the proxy credential file is written only when the
reader password is set). To add a new secret: add the `export VAR="CHANGE_ME"`
line to the `.envrc` emitter and register the name in the generator's secret
list, then consume it via `lookup('env', ...)`. See the secret-boundary table in
`.claude/rules/config-management.md`.

## Convention: syslog forwarding

Host and service logs converge on the log server over syslog:

- `common` forwards host **auth** events via rsyslog to
  `common_log_server_address` (emitted into `all.vars` only when a log server is
  enabled); it also forwards journald to syslog. The auth syslog port is a role
  default.
- The DNS front-end taps query logs; `dns_collector` reshapes them to syslog and
  forwards to `dns_collector_syslog_endpoint` (the log-server IP, auto-wired by
  the generator on the DNS-dist group when a log server is present).
- On the log server, `otelcol` receives the syslog streams and sinks them to the
  object store (primary) with an optional analytics HEC exporter (enabled only
  when that service is enabled).
- Syslog ports are currently duplicated across role defaults rather than emitted
  from one config field (a known low-priority cleanup) — keep them consistent if
  you touch them.

## Workflow

Use the `/ansible-deploy` (full pipeline) or `/ansible-run` (code already
written) skills. Pre-flight: verify every CLI flag a role uses against the
target host's installed version — static review misses version-specific
behaviour. Roles are for **fresh deployment**; one-off cleanup of live-host
state is done manually, not baked into a role.
