# Design: Issuing-CA Provisioner Naming (ACME + JWK)

Status: built and verified in sandbox on 2026-12-21 by a full cold rebuild. The live CA has
`jwk` (JWK) and `acme` (ACME), and serves `/acme/acme/directory`. Not yet in production.

## Goal
The issuing CA has two provisioners. The JWK provisioner issues certificates to in-repo
services that enroll with a provisioner password (object store, artifact server,
analytics). The ACME provisioner serves external ACME clients. Today the JWK
provisioner is named `acme`, and `step ca init` therefore names the ACME provisioner
`acme-1`. Clients end up enrolled against an unexpected directory URL
(`/acme/acme-1/directory`), and anyone reading the provisioner list sees a provisioner
called `acme` that is not an ACME provisioner. The PKI rebuild re-creates the CA from
scratch, so there is no live migration to manage. This design fixes the names, defines
each name exactly once, and adds checks so the mistake cannot come back.

## Key finding
The `acme-1` name is a side effect of how step names provisioners, not a separate
setting. `step ca init --acme` always names its ACME provisioner `acme`, except when the
first (JWK) provisioner passed via `--provisioner` is also named `acme`. In that one
case it appends `-1` (smallstep/certificates `pki/pki.go`, `GenerateConfig`; see
smallstep/cli#1018). No init flag sets the ACME name directly. Giving the JWK
provisioner any other name therefore yields an ACME provisioner named `acme`, with no
other change.

## Design Decisions
| # | Decision | Choice | Rationale |
|---|---|---|---|
| 1 | ACME provisioner name | `acme`; directory URL `/acme/acme/directory` | step's default and the least surprising URL for clients. Follows from #2 with no extra mechanism. |
| 2 | JWK provisioner name | `jwk` | Plain, says what it is, and cannot clash with the ACME default. |
| 3 | Creation mechanism | Keep the single native `step ca init --provisioner <jwk name> --acme` | One init step with no post-init idempotency work. An explicit `step ca provisioner add` only pays off with several ACME provisioners, which are deferred. |
| 4 | How consumers learn the JWK name | pki provides a capability `ca.jwk_provisioner`. The JWK consumers declare it in `consumes` next to `ca.url`. Their hardcoded per-role defaults go away. | Dependencies are contracts, never names. Re-converge reporting covers a future rename. The original bug was a name hardcoded in several places. |
| 5 | Single source of the JWK name | Defined once as a config default in pki's manifest (issuing CA instance). The init task, the `ca.jwk_provisioner` value and the verifier all read that one value. | No second copy anywhere: not in shared group vars, not in a Python emitter, not in the verifier. |
| 6 | Init-time guard | The issuing-CA role asserts the JWK name is not `acme` before `step ca init`, with a message pointing to this record | Catches the one input that silently re-creates `acme-1`, before a CA exists. |
| 7 | Tier-1 verify | (a) `/acme/acme/directory` returns a directory with `newNonce`, validated against the root; the name `acme` is hardcoded as a named constant. (b) The live CA has a JWK provisioner whose name equals the configured value, read from the generated inventory. | (a) checks the URL clients depend on; `acme` is step's default, not configuration. (b) checks that config, init and consumers agree, without inventing a third copy of the name. |
| 8 | Exact provisioner set | Not gated in Tier-1. Left to the Tier-2 collector and sanity sweep. | A strict equality gate would block any provisioner added on purpose later. Whether the set is right is a judgment call, not a gate. |

## Prerequisite: generic self-config flow
Decision 5 needs a component's own manifest config to reach its own roles generically.
That path does not exist yet. Today a component's own vars reach its roles through
special cases in the core: per-component branches in the inventory emitter, a dedicated
PKI group-vars emitter, and hand-maintained PKI vars in the shared `group_vars/all`.
This breaks intent #1 of `component-architecture.md`. It is designed in
`component-self-config.md`, and this design's implementation lands on top of it. Until then, do not add the JWK name to any of the existing special-case channels.

## Change Summary
| Area | Change |
|---|---|
| pki manifest | Issuing-CA config default for the JWK name (`jwk`). New `provides: ca.jwk_provisioner` rendered from it. |
| Issuing-CA role | `--provisioner` reads the manifest-derived var. New assert (≠ `acme`). The misleading `step_ca_acme_provisioner_name` is removed from shared vars. |
| JWK consumers (object store, artifact server, analytics) | `consumes: ca.jwk_provisioner`. The hardcoded `*_jwk_provisioner: acme` defaults are removed. TLS tasks and renewal-unit templates are unchanged apart from the var source. |
| pki `verify.sh` | Directory-URL check and JWK-name check (#7). The comment saying it "makes no trust-model change" is updated: the names are now a decided contract. |
| Golden baselines | Updated for the new capability and consumer vars. |
| Docs | The PKI guide records the provisioner names, the directory URL and the step naming quirk. |

## Open Items (deferred, not forgotten)
- **Current production provisioner state.** Not checked; parked by the operator. It
  doesn't matter for a from-scratch rebuild, but the client re-enrollment runbook should
  confirm which clients actually used ACME and which URL each one used.
- **Client re-enrollment runbook.** External ACME clients move to `/acme/acme/directory`
  under the new root. This is part of the rebuild runbook, not this record.
- **ACME directory as a capability** (`ca.acme_directory`). Add it when an in-repo ACME
  client exists. Not needed now.
- **Per-client-class ACME provisioners** (different claims or durations). This would be
  the point to switch decision #3 to an explicit `provisioner add`.
- **x509 name-policy / wildcard scope.** A separate trust-model item.

## Audit (Phase 3)
- **Unvalidated assumptions:** step's naming behavior was read from upstream `master`,
  not from the installed release. The sandbox's observed `acme`/`acme-1` pair matches
  it, and the first sandbox build under this design confirms it (verify #7a). The other
  assumption is that manifest defaults reach the capability renderer and the new
  self-config path; the prerequisite design must guarantee this.
- **Missing decisions:** none for naming. The mechanism belongs to the prerequisite design.
- **Likely fine, worth confirming:** the shared provisioner-password secret keeps its
  current name. Only the provisioner name changes, not the secret.

## Execution boundary
- Sandbox only. Implement after the self-config prerequisite has landed. Rebuild the
  sandbox issuing CA from scratch so init runs with the new names, then run
  `make verify-all`.
- Out of bounds: any production action, and any change to the x509 name policy or to
  durations and claims.
- Confirm at runtime: the installed step release produces `acme` when the JWK name is
  not `acme` (verify #7a covers this).
