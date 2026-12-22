# Design: Component Self-Config → Role Vars

## Goal
The component refactor (`component-architecture.md`) made values that cross component
boundaries generic: capabilities, resolved without the core knowing component names. It
left the other half special-cased: a component's own config reaching its own roles. That
path runs through a per-component `if` ladder in the inventory emitter, a PKI-only
group-vars emitter, a hand-maintained shared `group_vars/all` file and Nexus-specific
validators in the core. This breaks intent #1 of the architecture record (adding a
component must not touch central files). The issuing-CA provisioner bug
(`acme-provisioner-naming.md`) is what it costs: a value with no defined owner gets copied
wherever it is used. This design gives every kind of value exactly one owner, and makes
the self-config path as generic as the capability path. It is the prerequisite the naming
record names.

## Placement rule
To place a value, ask these questions in order:

1. **Is it a secret?** It goes in `.envrc`; the manifest `env:` declares its name.
2. **Does another component need it?** The owner declares it in `provides:` and the user
   in `consumes:`. A consumer's defaults never hold a provider's value.
3. **Can it differ per environment or instance?** It goes in `config/<env>.yml`. Its
   default goes in the manifest's `config.defaults`, and the manifest's `vars:` maps it to
   the role's var name.
4. **Otherwise it is a constant, or it is computed from the above.** It goes in the role:
   `defaults/` for constants, Jinja for computation. If several of the component's roles
   need it, it goes in a vars-only role.

The core owns only what no component owns: the controller layout, run parameters and the
domain.

## Design Decisions
| # | Decision | Choice | Rationale |
|---|---|---|---|
| 1 | Placement rule | One owner per kind of value (above). The committed shared `group_vars/all` file for PKI is dissolved. | The same rationale as architecture intent #1. The provisioner bug was a value without an owner, copied to each place it was used. |
| 2 | Declaration form | An explicit per-instance `vars:` map in `component.yml`, rendered by the same `{field}` template engine as `provides:`. A value that is a single reference (`"{tls}"`) passes through with its type (bool, list, dict). Roles keep their var names. | The mapping lives with the component, not in core Python, and can be found with grep. Infrastructure fields don't leak into role vars, and a typo doesn't create a var. A naming convention would rename vars and leak fields; a single dict var would mean rewriting every role. |
| 3 | Derivation power | **The generator resolves facts; roles decide policy.** The template context is the merged config plus pseudo-fields (`{ip}`, `{ip_cidr}`, `{domain}`, `{scheme}`, `{host}`, the resolved `{network_cidr}`, and sibling-instance refs within the same component such as `{auth.ip}`). Computation happens in role Jinja; for example, the DNS front-end ACL is the union of its network and client CIDRs. No component Python hooks and no expression language in the manifest. | The generator knows the deployment graph; the role knows what the daemon's settings mean. This is the same split capabilities use. Accepted cost: the effective ACL is no longer visible in the inventory or pinned by goldens, so it is checked by verify/collect instead. |
| 4 | Component-specific validation | The generator validates only generic things: manifest `config.required`, unknown keys (#9), and output the serializer can write. What a component's values mean is asserted by its own role. The Nexus escaping checks go away (the emitter uses a YAML serializer). Its type and required-repo checks become one Nexus role assert. `validation.py` no longer contains any Nexus code. | The facts-vs-policy split (#3) applied to validation. The required-repo list is a value that crosses components without an owner, so its real fix is its own design (Open Items). |
| 5 | Output channel | Every generated role var goes inline in `hosts.yml` group `vars:`. The generator writes no `group_vars` files. Each group has two labeled sections (its own vars and consumed capabilities), sorted. Each var carries a comment naming its source (`# services.<c>.fqdn`, `# ca.url ← pki.issuing_ca`); a list gets one comment on its key. | Agents asked about a host need "what value" (one file, or `ansible-inventory --host`) and "why, and where do I change it" (the source comment). One file avoids cleaning up stale files. The output is deterministic, so goldens pin it. |
| 6 | Constants shared within a component | A vars-only role per component (defaults, no tasks), listed in `meta/dependencies` of each role that needs it. PKI's shared constants move there. | Verified on ansible-core 2.21: role defaults are not visible to later plays. Playbook-adjacent `group_vars/` and `vars_files` silently override generated inventory vars. Dependency defaults have the lowest precedence and are visible in every play that uses a dependent role. This is a less common Ansible idiom, so it is documented in the component guide. |
| 7 | Controller trust location | Core-owned: one `all.vars` entry, `controller_pki_dir`, anchored on `inventory_dir`. The shared baseline role reads the root cert from it, the PKI root role writes it there, and the `.envrc` emitter and loop script use the same definition. Whether the cert exists stays a runtime check (cold-start phase logic). No `ca.trust` capability. | The controller layout is a core fact and doesn't vary with the provider. A capability would leave the core's `.envrc` emitter and loop script as second owners. A private CA would publish to the same location. `inventory_dir` was verified to be stable regardless of where the playbook lives. |
| 8 | Migration and oracle | Six slices, behavior first and formatting last, one commit each. See Migration. | Each golden diff can be reviewed on its own. The final rebuild covers what goldens can't see. |
| 9 | Unknown config keys | `make configure` errors on any `services.<c>` key that isn't in the instance's required, optional or defaults lists (plus `enabled`). | Under `vars:`, a typo silently becomes a missing var. Fail loudly at configure time. |
| 10 | Shell consumers of core facts | `controller_pki_dir` is also emitted into the generated `.env.mk` for the loop script. | Bash can't import the Python definition. `.env.mk` is the existing generated channel to make and the scripts. |

## Target architecture
```
 config/<env>.yml (+.local.yml) ─┐  discover → load → validate (generic) → merge
 components/<n>/component.yml ───┼► (manifest defaults ⊕ env block) → context (+ pseudo-fields)
 core facts, CORE_CONSUMES ──────┘  → render vars: / provides: → resolve consumes: → emit
                                         │
                                         ├► terraform/<env>.tfvars
                                         ├► ansible/inventory/hosts.yml
                                         │    all.vars      core facts + core consumes
                                         │    <group>.vars  own vars / consumed, with sources
                                         └► ansible.cfg · .envrc · .env.mk
 Runtime: inventory group vars > role defaults and vars-only role defaults (generated values win).
 Roles compute policy and assert what their values mean.
```

## Change Summary
| Area | Change |
|---|---|
| Generator core | A generic `vars:` render step; typed passthrough; `{network_cidr}` and same-component sibling refs in the template context; a YAML serializer for structured values; source comments and sections; unknown-key validation; `controller_pki_dir` in `all.vars` and `.env.mk`. |
| Removed from core | The per-component self-vars ladder in the inventory emitter; the PKI group-vars emitter and its two output files; the Nexus validators in `validation.py`; the matching entries in the public test surface. |
| Manifests | Each component gains `vars:` mapping its config to its role vars. PKI derives the CA hostname once, and both its `vars:` and `ca.url` use it. |
| DNS front-end role | Computes the ACL from the network CIDR and client CIDRs it receives. A new verify/collect check covers the effective ACL. |
| Nexus role | One assert for repo shape and required repos (merged with the list in its verify tasks). |
| PKI | A new vars-only role carrying the shared constants. The committed `group_vars/all` PKI file and its gitignore carve-out are deleted. Paths use `controller_pki_dir`. |
| Shared baseline role | The root-cert path comes from `controller_pki_dir`. |
| Goldens and tests | PKI vars goldens removed; inventory golden regenerated deliberately, slice by slice; test harness updated alongside. |
| Docs | The placement rule and vars-only role convention go into `component-architecture.md` and the component guide. The genconfig and emit agent docs drop the "extend the emitter and validator per service" guidance. The detailed engine reference lives there. |

## Migration
| # | Slice | Expected golden change |
|---|---|---|
| 1 | Generic `vars:` engine; migrate the two simple TLS components | Byte-identical. If today's scalar formatting can't be reproduced, a formatting-only diff. |
| 2 | Migrate Nexus with the serializer; validation moves to the role assert | List formatting only |
| 3 | Migrate the DNS front-end: inputs in the manifest, the ACL in the role, the new ACL check | The ACL becomes its inputs |
| 4 | Fold PKI in: emitter and files deleted, hostname derived once, vars-only role, shared file dissolved, `controller_pki_dir` | PKI vars appear inline |
| 5 | Source comments and sections; unknown-key validation | Comments only |
| 6 | Docs | none |

Gates: each slice passes `test-golden.py` (only the expected diff), `test-generator.py` and
`make lint`. The run ends with a sandbox cold rebuild through the loop, then
`make verify-all`.

## Open Items (deferred, not forgotten)
- **`apt.repo` capability: design next, before production.** The PKI and DNS roles
  hardcode the names of Nexus upstream repos. The required list is repeated in the
  core validator (removed by #4), Nexus's verify tasks and the config example. The
  opening position: consumer components declare the upstream repos their roles need,
  Nexus consumes them all (`many`), and `config/<env>.yml` keeps per-environment upstream
  URL overrides and operator extras. The operator leans toward central config; weigh
  "one place to review every upstream production reaches" there.
- **The `.envrc` emitter's state-backend branch.** It is the same special-casing in a
  different output file (Terraform backend env, not role vars). Out of scope.
- **The loop script reads PKI config keys by name.** This is a harness concern. Out of
  scope.

## Audit (Phase 3)
- **Verified live:** the Ansible var-scoping behavior behind #6, and `inventory_dir`
  anchoring for #7 (ansible-core 2.21).
- **Confirm during implementation:**
  - Slice 1 can reproduce today's scalar formatting.
  - Typed passthrough for lists and dicts (new code: the `provides:` renderer only
    handles plain values).
  - Sibling refs need the template context to expose sibling blocks as objects that
    support attribute access.
  - ansible-lint accepts a defaults-only role.
- **Likely fine:**
  - The config shape doesn't change, so no edits to the env config files beyond any
    undeclared keys #9 surfaces.
  - Role var names don't change, apart from the misleading provisioner var removed by
    the naming record.
  - Private components go through the identical engine.

## Execution boundary
- Sandbox only. Generator, manifests, roles, goldens, tests and docs. Ending with a
  sandbox cold rebuild through the loop and `make verify-all`.
- Order: this record, then `acme-provisioner-naming.md` on top (sharing the same PKI
  rebuild), then the `apt.repo` design. All before any production rebuild.
- Out of bounds: production config or any production action; the `.envrc` state-backend
  branch; loop-script restructuring beyond reading `controller_pki_dir`; the `apt.repo`
  change itself.
- Confirm at runtime: if #9 flags keys in the existing sandbox config, stop and report
  them rather than deleting them; the operator decides whether each one is a typo or an
  undeclared field.

## Implementation notes
Implemented and verified 2026-12-21: sandbox built from nothing, `make verify-all` green, and
the live dnsdist ACL followed a `client_cidrs` change both ways. What the record left open or
implementation changed:
- **#3/#4 CA hostname.** "Derived once" needed one more reference form: `provides:`
  templates accept `{vars.<name>}`, one of the instance's own rendered `vars:`.
- **#5 Leftover files.** Ansible lets `inventory/group_vars/` override inline group vars, so
  a leftover generated file would shadow current values. `make configure` deletes files
  there that carry the generator's own header.
- **#6 Role name.** The vars-only role is named after the shared var prefix (`step_ca`), so
  ansible-lint's role-prefix rule passes without exceptions.
- **#7 Localhost plays.** `inventory_dir` is undefined for implicit localhost. A play on
  localhost reads `controller_pki_dir` through an inventory host's `hostvars`.
- **#8 Goldens.** Slices 1 and 2 were both byte-identical. Slice 5 also reorders vars (the
  sections are sorted); the parsed inventory is unchanged.
- **#9 `resources`.** The documented per-environment `resources:` override was in no
  manifest; the VM/LXC instances now declare it.
