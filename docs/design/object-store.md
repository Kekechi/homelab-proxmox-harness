# Design: Object store (MinIO replacement)

Status: built and verified in sandbox on 2026-12-21: all 12 acceptance tests pass, ending in a full cold rebuild

## Goal

MinIO's open-source server is archived and receives no security fixes, yet it holds the
Terraform state and the log archive. Replace it with RustFS as a component named for its job,
and remove product names from the core so the next replacement stays inside one component.

## Design Decisions

| # | Decision | Choice | Rationale |
|---|---|---|---|
| 1 | Software | RustFS, exact version and checksum pinned, 1.1.0 or newer. Fallback: SeaweedFS | Very active project; a single S3 endpoint with authentication; synced writes by default. 1.1.0 is the first release with fixes for every advisory published so far |
| 2 | Admin client | RustFS's `rc`, pinned, on the controller; replaces `mcli` | The vendor's own client; covers buckets, versioning, users, policies and expiry |
| 3 | Host | Unprivileged LXC outside the Terraform graph, as today; 2 GB RAM | It stores the state, so it cannot be managed by that state. 2 GB is the documented minimum |
| 4 | Filesystem | The container's normal filesystem, provided it is ext4 or XFS | XFS is recommended upstream mainly for scale; ext4 is not rejected. XFS would mean a VM. If it turns out to be ZFS, return to the operator |
| 5 | Component | `components/object_store`, role `rustfs`, provides `s3.endpoint` | Named like `dns` and `log_server` |
| 6 | Core naming | `S3_*` variables; the core finds the `s3.endpoint` provider by capability; loop scripts use neutral names (`--keep-state`) | Core knows capabilities, not products |
| 7 | Hardening | Console off; FTP, SFTP and WebDAV left off; update check off; deploy fails if root credentials are unset; runs as its own unprivileged user | Upstream defaults include an enabled console and well-known credentials |
| 8 | Scoped keys | One key for Terraform state, one write-only key for logs. Restoring an old state version uses the root credentials | Smallest useful permissions; most past advisories concern access control |
| 9 | State locking | `use_lockfile = true` | Closes the gap recorded in the threat model |
| 10 | Terraform | Pin moves from `~> 1.10.0` to `~> 1.17.3` (root and modules) | Current stable; S3 locking is generally available since 1.11. Provider pin unchanged |
| 11 | State recovery | Bucket versioning, all versions kept. `make apply` also saves a dated copy on the machine that ran it: outside the repo, owner-only, last 30 | Versioning does not survive losing the container. A failed copy warns loudly and does not fail the apply |
| 12 | Log retention | gzip uploads; expire after 180 days, set by the deploy | Expiry was a manual step before |
| 13 | Log batching | Upload every 5 minutes, with the batch size raised to match | Every small object costs a directory and a file; one-minute batches could approach the filesystem's file limit. A crash can lose up to 5 minutes of logs |
| 14 | Disk | 50 GB, configurable per environment; verify warns at 70% of space or file count | No bucket quota: upstream does not credit deleted data (rustfs#9425), so expiry could cause false refusals. Accepted: nothing hard-stops runaway logs |
| 15 | Existing data | Start empty; nothing is migrated | Production is a full rebuild |
| 16 | TLS and port | Port 9000. HTTP first, HTTPS once the PKI exists. Automatic certificate reload on | Keeps the current cold-start order; reload is off by default upstream |
| 17 | Updates | Bump version and checksum, test in sandbox, then production. Operator watches upstream releases and security alerts, monthly at least | Fixes land in new releases, not always in older ones |

## Component Summary

| Piece | Change |
|---|---|
| `components/object_store/` | New: manifest, config fragment, playbook, role, bootstrap, verify, collect |
| `components/log_server/` | `rc` bucket and key setup, gzip, expiry, batching, `S3_*` names, end-to-end delivery check |
| `scripts/genconfig/`, `Makefile`, `scripts/loop/` | Product names removed; endpoint resolved by capability; state copy after apply |
| `terraform/` | Backend comments, locking, version pin |
| Docs, rules, skills, examples | Updated; `docs/threat-model.md` locking section revised |
| `components/minio/` | Deleted after every acceptance test passes |

The log delivery check is new because the current verify only proves the service is configured,
not that a log reaches the bucket.

## Acceptance tests (sandbox)

1. Two simultaneous applies: exactly one proceeds, and the lock is released afterwards.
2. An older state version can be restored.
3. Each scoped key is refused on the other bucket; unsigned requests and the well-known default
   credentials are refused.
4. From another host, only SSH and S3 answer.
5. State is intact after a hard power-off right after an apply.
6. Memory stays bounded at 2 GB under sustained log-like writes, listing and deletes.
7. Record the log compression ratio. Below 2x, a 180-day archive no longer fits comfortably.
8. Expiry removes old objects without manual steps.
9. Bootstrap re-runs cleanly.
10. With TLS on, a renewed certificate is served without a restart.
11. A test log line sent to the log server appears in the bucket.
12. One uninterrupted destroy and rebuild, then `make verify-all`.

## Open Items (deferred, not forgotten)

- Log bucket quota: reconsider once rustfs#9425 is fixed.
- Known upstream bug (rustfs#10820): on a single disk, an object with damaged metadata cannot be
  overwritten in a versioned bucket. Recovery path: the saved state copy into a fresh bucket.
- Production: remove the old MinIO last, because tearing down through the old checkout needs its state.
- Scheduled Proxmox backup of the container: optional addition for production.
- Provider upgrade: a separate change.

## Execution boundary

- Sandbox only. Start after any other run on this repo has finished.
- Do first: the loop loads `.envrc` before the object store phase.
- Pinned Terraform and `rc` go in the user's own bin directory; system packages are left alone.
- `config/<env>.yml` and `.envrc` key renames: sandbox may be edited; production is a written
  list for the operator.
- Stop and return to the operator if tests 1, 3, 5 or 6 fail. Do not switch to the fallback
  without a decision.
