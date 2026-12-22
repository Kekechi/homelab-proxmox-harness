# Updating Hosts

| What | How it is updated |
|---|---|
| Distribution packages, including security fixes | Automatically every day (`unattended-upgrades`, set up by the `common` role) |
| Everything from apt, including PowerDNS and step-ca | `make update` |
| PowerDNS moving to a new release series | See "New PowerDNS series" below |
| Software pinned in a role (Nexus, RustFS, the collectors) | See "Pinned software" below |

Nothing reboots a host unless you ask for it with `REBOOT=1`. Containers run the Proxmox node's
kernel, so kernel fixes reach them only when the node itself is rebooted (not managed here). Deploying a component does not upgrade the host's
packages, except on the host's first setup.

## `make update`

```bash
make update                    # every host, sandbox
make update HOST=<name>        # one host, by inventory name
make update REBOOT=1           # also reboot the hosts that need it
make update ENV=production     # operator only
```

Hosts are updated one at a time in component order. Each host gets a full package upgrade, then
services still running replaced files are restarted. If anything changed, the component's
`verify.sh` must pass before the next host starts; otherwise the run stops and the summary lists
the hosts it did not reach.

The summary also names hosts that:

- **need a reboot:** run `make update REBOOT=1`. It reboots a host only when one is due, waits for
  it to return and runs the component's checks before the next host starts. Expect a short
  outage of each service, and lost log lines while the object store is down.
- **were unreachable:** expected for the root CA, which is kept powered off. Start it, run
  `make update HOST=<root CA>`, and power it off again.

It needs the same environment as a deploy (`.envrc` loaded, and the object store's name
resolvable when its TLS is on), because the log server check reads from the bucket. That check
takes up to 6 minutes.

## Pinned software

1. Change the version and checksum in the role's `defaults/main.yml`.
2. Collectors only: `make upload-artifacts`. It downloads every pinned file on this machine,
   checks its checksum and puts it in Nexus. Files already there are skipped. It needs
   `NEXUS_ADMIN_PASSWORD` and internet access.
3. `make ansible-<component>`. A replaced program is always restarted.
4. `make verify-<component>`. It fails if the running version is not the pinned one.

There is no rollback: a service that fails its update is rebuilt. For Nexus that loses the
package cache and the uploaded files. RustFS holds the Terraform state, so decide how to go
back before its next update.

Nexus Community Edition must be able to send its telemetry to Sonatype. After 30 days of failed
uploads it turns read-only. `make verify-nexus` fails when the uploads are failing.

## New PowerDNS series

1. Change `name` and `distribution` of the repo in `components/dns/component.yml`, then `make configure`.
2. `make ansible-nexus` creates the new repo.
3. `make ansible-dns` upgrades the package, because its series changed. Otherwise a deploy never
   upgrades it.
4. `make verify-dns` checks that the running daemons are from the configured series.

The old repo stays in Nexus and `make collect-nexus` lists it as undeclared. Delete it by hand.
