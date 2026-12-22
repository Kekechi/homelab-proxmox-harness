# Design: Upstream Repo Requirements as Capabilities

Status: built and verified in sandbox on 2026-12-22 by a full cold rebuild. Production still has
the old repo names and config keys.

## Goal
Component roles hardcode the names of the Nexus repos they install from. The required list
is repeated in the core validator, the Nexus verify tasks and script, the config example and
the test fixtures. Each role also holds a second copy of the upstream URL for its direct
(no Nexus) branch. This design gives each repo spec one owner, the component that needs it,
and delivers it to Nexus through the capability engine. It covers apt proxy repos and raw
hosted repos. It builds on `component-self-config.md`, which must be in place first.

## Two flows, opposite directions
| Flow | Direction | Capability |
|---|---|---|
| Requirement: "a repo with this spec must exist" | component → Nexus | `apt.repo`, `artifact.repo` (new) |
| Service: the base URL packages are fetched from | Nexus → component | `apt.source` (exists) |

`provides` means "I originate this value", not "I serve this service". `dns.record` already
works this way. A role builds its URL from the `apt.source` base and its own repo name.

## Design Decisions
| # | Decision | Choice | Rationale |
|---|---|---|---|
| 1 | Scope | Two capabilities: `apt.repo` for apt proxy repos and `artifact.repo` for raw hosted repos. | Both have the same ownership problem but different shapes. Nothing creates the raw repo the log collector role fetches from, and the config example names a different raw repo than the Splunk role uses. |
| 2 | Ownership | The component that needs a repo declares it. Nexus consumes all of them (`many`). Nexus config keeps only `extra_apt_repos` and `extra_artifact_repos`, for repos nothing in this repository uses. | Env config is gitignored, so a central list is uncommitted and synced by hand. A version bump becomes one commit in one component. The generated inventory, with its source comments, is the one place to review every upstream. |
| 3 | Contract | `apt.repo` is `{name, remote_url, distribution, flat}`, with `flat` optional and false by default. `artifact.repo` is `{name}`. The spec is one dict in the manifest's `config.defaults`; `provides:` sends it to Nexus and `vars:` sends it to the role. An instance may provide several. Signing keys stay in the roles. | The role needs the whole spec: the direct branch uses the URL and suite, the Nexus branch the name and suite. No new manifest schema. |
| 4 | Core-owned repos | A committed `ansible/core.yml`, shaped as a subset of a component manifest. It holds the Debian and Smallstep specs and delivers them to `all.vars`. `CORE_CONSUMES` moves into it. | These are deployment facts, not generator logic. The shared baseline role, the shared step client role and PKI read them from one place. |
| 5 | Duplicates | Identical specs under one name merge, and the source comment lists every provider. Differing specs fail `make configure`, naming both sources. This is a generic option on `many` consumes (`unique_by: name`). An extra that collides with a provided repo fails a Nexus role assert. | A component can't name another component to share its repo, so identical declarations must be legal. The extras check reads Nexus config, so it belongs to the Nexus role (self-config #4). |
| 6 | Per-environment override | Env config merges into dict defaults key by key. Overrides are for environment facts, such as a mirror's `remote_url`. | Today's shallow merge would replace the whole spec, so a URL override would also pin the version. To hold production on an older version, deploy it from an older commit: the spec and the role are versioned together. |
| 7 | Drift | Nexus updates a repo in place when its settings differ from the spec. If the API can't do that, verify fails and the operator fixes it. | Nexus only creates repos today, so an override of an existing repo would be ignored. |
| 8 | Orphans | Repos that are neither declared nor extras are reported, never deleted. | Raw repos hold uploaded content. A wrong desired set must not destroy it. |
| 9 | Run order | The re-converge report lists stale components in manifest `order`. No consumer pre-flight check. | Adding a repo makes Nexus stale, and Nexus must run before the component that needs it. |
| 10 | Verification | Tier 1: every declared repo exists, and the live apt settings match. Names come from the inventory. Tier 2: orphans and empty raw repos. | Raw repos are legitimately empty until the operator uploads to them, so that can't be a hard gate. |
| 11 | Names | Convention: `<format>-<type>-<source>[-<distribution>]`. The owner picks the name. It is documented and checked in review, not enforced by code. | A name is only a join key; uniqueness is what matters and #5 checks it. With the distribution in the name, a version bump creates a new repo instead of changing a live one. |

## Repos
| Owner | Repos |
|---|---|
| core | `apt-proxy-debian-trixie`, `apt-proxy-debian-trixie-updates`, `apt-proxy-debian-trixie-security`, `apt-proxy-smallstep` (flat, so no distribution) |
| dns | `apt-proxy-powerdns-trixie-auth-50`, `apt-proxy-powerdns-trixie-rec-54`, `apt-proxy-powerdns-trixie-dnsdist-21`, `raw-hosted-dns-collector` |
| log_server | `raw-hosted-otelcol-contrib` |
| splunk | `raw-hosted-splunk` |
| Nexus extras (operator) | `apt-proxy-proxmox-pve-trixie`, `apt-proxy-proxmox-ceph-squid-trixie`, `apt-proxy-ubuntu-<release>` |

The Docker and Terraform repos have no consumer here and stay constants in the Nexus role.

## Migration
| # | Slice | Expected golden change |
|---|---|---|
| 1 | Engine: dict values in `provides:`, key-by-key merge, `unique_by`, ordered re-converge report | None |
| 2 | `ansible/core.yml` replaces `CORE_CONSUMES`; core specs reach `all.vars` | New spec vars |
| 3 | Components declare their repos; roles read the spec in both branches; Nexus consumes them plus extras; new names; the extras assert | Nexus repo list and per-component spec vars |
| 4 | Nexus in-place update; Tier 1 and Tier 2 checks | None |
| 5 | Docs: the meaning of `provides` in `component-architecture.md`, the repo pattern and naming convention in the component guide, the generator agent docs, the review checklist, new names in the non-managed host guide, Scope B in `apt-fallback-policy.md` | None |

Gates: each slice passes `test-golden.py` (only the expected diff), `test-generator.py` and
`make lint`. The sandbox is then verified in three steps:
1. **Rebuild before this record.** `component-self-config.md` and `acme-provisioner-naming.md`
   finish with their own cold rebuild and `make verify-all`. That is the known-good baseline.
2. **Converge this record onto that running sandbox.** This covers what a cold rebuild can't:
   the re-converge report and its order, and the old repo names showing up as orphans. Then
   change one repo's `remote_url` in the sandbox config, re-run Nexus, confirm the update, and
   revert it.
3. **Cold rebuild again**, then `make verify-all`. This proves the bootstrap path with the new
   repos and names.

## Open Items (deferred, not forgotten)
- **Consumer pre-flight.** Extends Scope B in `apt-fallback-policy.md` to "Nexus is up but the
  repo is missing". For a raw repo, `fail` mode reports this as a failed fetch, and `upstream`
  mode silently uses the upstream.
- **Core as a component.** Considered and rejected for now. It needs a way to target every
  host, and components would have to name another component to reuse its shared roles.
  `ansible/core.yml` keeps the manifest shape, so a later move stays cheap.
- **Hosts outside Ansible.** Hypervisor nodes and other non-managed hosts that install through
  Nexus have the old repo names in their apt sources. The operator updates them as part of the
  production change.

## Audit (Phase 3)
Confirm during implementation:
- The in-place update endpoint and the apt field names it returns. The public docs don't cover
  them; read the instance's own API spec. This decides which half of #7 applies.
- One instance can provide the same capability more than once (the code suggests it can).
- The re-converge snapshot is stable when values are dicts.
- A missing apt repo fails the play at `apt update`.

Config migration: `apt_proxy_repos` and `raw_hosted_repos` go away. Operator entries move to
the `extra_*` lists and the rest are deleted. The unknown-key check from self-config #9 flags
the old keys.

## Execution boundary
- Sandbox only: generator, manifests, `ansible/core.yml`, roles, verify and collect scripts,
  goldens, tests, docs and the sandbox config migration above.
- Order: `component-self-config.md`, then `acme-provisioner-naming.md`, then their rebuild, then
  this record and its own rebuild. All before any production rebuild.
- Out of bounds: production config or any production action; deleting any Nexus repo;
  uploading raw content; the `nexus_fallback` policy itself; non-managed hosts.
- Raw repos start empty after a rebuild. A rebuild runs in `upstream` mode; a component
  with no upstream fallback for its artifacts needs the operator's upload first.
