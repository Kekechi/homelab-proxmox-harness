#!/usr/bin/env python3
"""Release series of a PowerDNS product, as major.minor.

  series.py expected <inventory> <group> <var>   from the repo suite: trixie-auth-51 -> 5.1
  series.py live                                 from a daemon's /servers/localhost JSON on stdin
"""
import json
import sys

import yaml

if sys.argv[1] == "live":
    try:
        version = json.load(sys.stdin)["version"]
    except (ValueError, KeyError):
        sys.exit("no version in the API answer")
    # dnsdist answers "dnsdist 2.1.4", the others only the number.
    print(".".join(version.split()[-1].split(".")[:2]))
else:
    inventory, group, var = sys.argv[2:]
    with open(inventory) as f:
        suite = yaml.safe_load(f)["all"]["children"][group]["vars"][var]["distribution"]
    digits = suite.rsplit("-", 1)[1]
    print(f"{digits[0]}.{digits[1:]}")
