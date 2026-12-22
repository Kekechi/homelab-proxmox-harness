# Design: Updating Running Services

Status: built and verified in sandbox on 2026-12-22: in-place updates, repeat deploys, a full cold
rebuild including the root CA, and a reboot of every host. Not yet seen: a completed Nexus
telemetry upload. Production is not updated.

## Goal
Update a service that is already running, without rebuilding it. Distribution and vendor apt
packages already have a path (`make update`, see `../guides/updating-hosts.md`). This design
covers what that path does not: software pinned in a role, and a vendor package moving to a new
release series. It also brings the pinned versions up to date, and proves the flow in sandbox
before the production rebuild.

## Update flow
| Kind | Steps |
|---|---|
| apt packages, same series | `make update` |
| apt packages, new series (PowerDNS) | Change the repo in the manifest, `make configure`, `make ansible-nexus` (creates the repo), `make ansible-<component>` (upgrades the package), `make verify-<component>` |
| Pinned in a role | Bump version and checksum, `make upload-artifacts` (collectors only), `make ansible-<component>`, `make verify-<component>` |

## Design Decisions
| # | Decision | Choice | Rationale |
|---|---|---|---|
| 1 | Rollback | None. A service that fails its update is rebuilt. | Operator decision: failure is unlikely and the loss is acceptable. Lost with Nexus: its package cache and uploaded files. Snapshots were the first choice, but the sandbox storage does not support them. |
| 2 | Collector files | `make upload-artifacts` downloads each pinned file, checks its checksum and uploads it to the Nexus raw repo if missing. Version, filename and checksum are read from the role. The upstream fallback stays for cold starts only. | A bump stays a one-place change, and sandbox tests the path production uses. |
| 3 | Restart on change | Replacing a service's program always restarts it. | The DNS-collector role replaced the binary and left the old one running. |
| 4 | Series change | The deploy upgrades the package when its configured series changes. It does not upgrade it otherwise. | `state: present` left the old series installed. Same-series upgrades stay with `make update`. |
| 5 | Version check | Each `verify.sh` of a pinned service compares the running version with the pinned one. For PowerDNS it compares the series. | A missed restart or upgrade passed every existing check. |
| 6 | Nexus telemetry | Accepted. The role records the required acknowledgement, and `verify.sh` fails when Nexus reports that uploads are failing. | From 3.97 it is mandatory in Community Edition, and Nexus turns read-only after 30 days of failed uploads. Older versions only postpone it. |
| 7 | step-ca, step-cli | Stay unpinned | Current in sandbox; `make update` covers them. |
| 8 | Splunk | Out of scope | Pending deprecation. |

## Versions
| Software | From | To |
|---|---|---|
| Nexus | 3.91.0-07 | 3.99.2-01 |
| OpenTelemetry Collector | 0.150.1 | 0.167.0 |
| DNS-collector | 2.2.1 | 3.3.9 (2.5.0 if 3.x needs real rework) |
| PowerDNS Authoritative | 5.0 series | 5.1 series |
| Terraform provider `bpg/proxmox` | 0.99.0 | 0.127.0 (plan against the running sandbox: no changes) |
| PowerDNS Recursor, dnsdist, RustFS, Terraform | | unchanged, current |

## Test order
1. Update the running sandbox in place, one service at a time: OpenTelemetry Collector,
   DNS-collector, PowerDNS, Nexus. Each must pass its `verify.sh` before the next.
2. Run each deploy a second time. It must not restart or change the service.
3. Cold rebuild of the whole sandbox, root CA included, on the new versions and provider. It also
   covers the pending cold test of automatic updates and `make update`.

In-place comes first because a rebuild removes the old versions the test starts from.

## Before production
- Nexus must reach Sonatype's telemetry and download hosts. Check the firewall, and add a rule if needed.
- Run `make upload-artifacts` against production before deploying the collectors there.
- After Nexus is up, run `make ansible-pki` again. The CA hosts are built before Nexus and only
  then switch their apt sources to it.

## Open Items (deferred, not forgotten)
- Nexus accepts the telemetry acknowledgement and reports "Active", but had not sent a report yet.
  Run `make verify-nexus` a day later and look for a last successful upload. The check's failure
  path was not triggered either.
- RustFS has no newer release, so its in-place update is untested. Decide its rollback at the next
  release: it holds the Terraform state, so decision 1 does not cover it.
- The OpenTelemetry batch processor is deprecated upstream but still works. Move off it before it is removed.
- A newer LXC template and ansible-core patch release exist. Not part of this change.

## Execution boundary
- **May touch:** this repository, and every sandbox guest. The cold rebuild destroys and recreates
  all of them, including the root CA and the sandbox state store.
- **Out of bounds:** production, pushing to the remote, the agent host's network configuration, and
  removing the Splunk component.
- **Stop and ask:** if DNS-collector needs more than config changes, or a provider plan wants to
  replace a running guest before the rebuild.
