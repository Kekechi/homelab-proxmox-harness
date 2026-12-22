# scripts/genconfig/ — config generator (split package)

`generate-configs.py` is a thin shim; the implementation lives here, split per
the decided **per-output-artifact** boundary (per-domain was rejected because
the inventory and tfvars each span every service).
Don't read the whole package to make a small change — use the routing table.

## File → responsibility

| File | Holds |
|---|---|
| `main.py` | CLI entry (`main`, `--examples`), the write-orchestration sequence, and the public symbol re-export surface the shim + test harnesses rely on |
| `config.py` | `REPO_ROOT`, `CHANGE_ME`, `CONTROLLER_PKI_DIR`, `load_config` (deep-merges `config/<env>.local.yml`) |
| `discovery.py` | component discovery (`components/` + `components.local/`, collision = error), manifest validation, `instance_tf_key`/`instance_group`/`instance_config`/`declared_fields`; `load_core` (`ansible/core.yml` as an always-on, host-less component) |
| `render.py` | the template engine behind `vars:` and `provides:` (`InstanceContext`, `render_vars`, `var_sources`) and the YAML value serializer (`yaml_var`) |
| `capabilities.py` | consumes/provides resolution (`build_providers`, `resolve_consumes`, `unique_by`), re-convergence reporting |
| `helpers.py` | shared primitives: `_hcl_str` (null-if-empty), `_strip_prefix`, `resolve_network`, `_derive_dns_records`, `validate_cidr`, `validate_domain_name`, `atomic_write` (`.envrc` smart-merge, never deletes unknown keys), `write_file`, `_envrc_secret_vars` (derived from manifests), `remove_retired_group_vars` |
| `validation.py` | `validate_schema` — generic checks only (required fields, unknown keys, networks/nodes); component semantics belong to role asserts |
| `emit/tfvars.py` | `gen_tfvars` → `terraform/<env>.tfvars` |
| `emit/inventory.py` | `gen_inventory` → `ansible/inventory/hosts.yml` (groups from manifests; own + capability vars, each with a source comment) |
| `emit/envrc.py` | `gen_envrc` → `.envrc` non-secret portion |
| `emit/env_mk.py` | `gen_env_mk` → `.env.mk` |
| `emit/ansible_cfg.py` | `gen_ansible_cfg` → `ansible/ansible.cfg` (agent-host facts from config `agent:`) |
| `emit/config_example.py` | `gen_config_example` → `config/<env>.yml.example` (core skeleton + component fragments) |

## Task → file

| Task | Edit |
|---|---|
| Change a tfvars value | `emit/tfvars.py` |
| Change a component's group vars | its `component.yml` (`vars:` / `consumes:`) — no Python |
| Change what the shared roles get | `ansible/core.yml` — no Python |
| Change inventory layout or `all.vars` core facts | `emit/inventory.py` |
| Change a non-secret `.envrc` line | `emit/envrc.py` (per-component sections come from manifest `env:` blocks) |
| Change `.env.mk` | `emit/env_mk.py` |
| Add a validation rule | generic: `validation.py`; required field: manifest `config.required`; meaning of a value: an assert in the component's role |
| Add/lookup a component or capability | `discovery.py` / `capabilities.py` + the component's `component.yml` |
| DNS A-record / `/etc/hosts` derivation | `helpers._derive_dns_records` (shared) |
| Shared HCL/IP helpers | `helpers.py` |

## Cross-component values — capability resolution

Cross-component reaches are GONE from the emitters: values arrive via each
manifest's `consumes:` (resolved in `capabilities.py`) — e.g.
`otelcol_s3_endpoint` ← `s3.endpoint`, `dns_collector_syslog_endpoint` ←
`syslog.target`, `dns_records` ← `dns.record` (many), all.vars'
`nexus_apt_proxy`/`common_log_server_address` ← `consumes:` in `ansible/core.yml`.
`_derive_dns_records` (helpers) still feeds both the
/etc/hosts mesh and the implicit `dns.record` providers — enabled components
only.

## Who owns a value (engine reference)

Author-facing rule: `components/CLAUDE.md`. What the engine relies on:

| Kind | Owner | Reaches the role via |
|---|---|---|
| Instance facts, overridable defaults | operator config / manifest `config.defaults` | merged block → `vars:` |
| Exported / imported values | provider `provides:` / consumer `consumes:` | capability resolution |
| Deployment-graph facts (`{network_cidr}`, `{auth.ip}`, `{domain}`) | `render.py` | template context; siblings of the same component only |
| Constants, policy, value semantics | the component's roles | Ansible (role defaults, Jinja, asserts) |
| Core facts + run parameters (`controller_pki_dir`, `domain_name`, `nexus_fallback`, `common_internal_hosts`) | `emit/inventory.py` | `all.vars` |
| What the shared roles need: base repo specs, consumed capabilities | `ansible/core.yml` (override: top-level `core:` in env config) | `all.vars` |

An unset optional field yields **no var** under `vars:` (role defaults apply) and
an error under `provides:`. The generator writes no `group_vars` files: Ansible
would let them override the inline values, so `make configure` deletes leftovers
that carry its header.

Still special-cased, knowingly: `emit/envrc.py`'s state-backend branch and
`scripts/loop/run.sh` reading `services.pki.*`.

## The public surface is a contract

`main.py` re-exports every emitter, validator, and helper the test harnesses
reach via `gen.<name>` (they load `generate-configs.py` by path). If you add a
new top-level callable a test references, add it to `main.py`'s imports and
`__all__`.

## Tests

- `python3 scripts/test-golden.py` — byte-identical golden gate. Run after ANY
  change here. `--update` rewrites baselines (review `git diff scripts/golden/`)
  — only when you intend to change emitted output.
- `python3 scripts/test-generator.py` — unit tests (validation, engine, inventory,
  capabilities, `.envrc` merge). Keep green.

## Adding to the config

- **New field on a component**: declare it in the manifest (`optional` or
  `defaults`), map it in `vars:`, add it to the component's
  `config.example.yml.in`, run `make examples`. No generator change. If the golden
  fixture covers it: `test-golden.py --update` and review the diff.
- **New component**: `components/<name>/` — see `components/CLAUDE.md`. No
  central-file edits.
- **New value for the shared roles** (owned by no component): `ansible/core.yml`.
  Facts only the generator knows: `emit/inventory.py` `all.vars`.
