# Updating Hosts

| What | How it is updated |
|---|---|
| Distribution packages, including security fixes | Automatically every day (`unattended-upgrades`, set up by the `common` role) |
| Everything from apt, including PowerDNS and step-ca | `make update` |
| Software pinned in a role (Nexus, RustFS, the collectors) | Bump the version and checksum in the role, then `make ansible-<component>` |

Nothing reboots a host automatically. Deploying a component does not upgrade the host's
packages, except on the host's first setup.

## `make update`

```bash
make update                    # every host, sandbox
make update HOST=<name>        # one host, by inventory name
make update ENV=production     # operator only
```

Hosts are updated one at a time in component order. Each host gets a full package upgrade, then
services still running replaced files are restarted. If anything changed, the component's
`verify.sh` must pass before the next host starts; otherwise the run stops and the summary lists
the hosts it did not reach.

The summary also names hosts that:

- **need a reboot:** reboot them yourself, one at a time, then run `make verify-<component>`.
- **were unreachable:** expected for the root CA, which is kept powered off. Start it, run
  `make update HOST=<root CA>`, and power it off again.

It needs the same environment as a deploy (`.envrc` loaded, and the object store's name
resolvable when its TLS is on), because the log server check reads from the bucket. That check
takes up to 6 minutes.
