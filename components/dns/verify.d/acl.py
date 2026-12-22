#!/usr/bin/env python3
"""Normalize the dnsdist ACL for comparison (used by verify.d/dnsdist.sh).

  acl.py live                        API JSON on stdin -> sorted CIDR list
  acl.py expected <inventory> <group>  inputs from hosts.yml -> sorted CIDR list
"""

import ipaddress
import json
import sys


def normalize(cidrs) -> str:
    nets = {ipaddress.ip_network(str(c).strip(), strict=False) for c in cidrs if str(c).strip()}
    return " ".join(str(n) for n in sorted(nets, key=lambda n: (n.version, n)))


def main():
    if sys.argv[1] == "live":
        acl = json.load(sys.stdin)["acl"]
        print(normalize(acl.split(",") if isinstance(acl, str) else acl))
        return
    import yaml
    with open(sys.argv[2]) as f:
        gvars = yaml.safe_load(f)["all"]["children"][sys.argv[3]]["vars"]
    print(normalize(["127.0.0.0/8", gvars["pdns_dnsdist_network_cidr"],
                     *gvars["pdns_dnsdist_client_cidrs"]]))


if __name__ == "__main__":
    main()
