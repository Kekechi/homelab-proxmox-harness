#!/usr/bin/env python3
"""Compare the repos the inventory asks for with what Nexus has (verify.sh, collect.sh).

  repos.py request <inventory>   curl config (-K -) that reads the live state; carries
                                 the admin login, so pipe it, never print it
  repos.py verify <inventory>    that curl's output on stdin -> "PASS|FAIL <text>" lines
  repos.py report <inventory>    same input -> undeclared repos and empty raw repos
"""

import json
import os
import re
import sys

import yaml

API = "http://127.0.0.1:8081/service/rest/v1"
# Only these kinds are ever declared; docker and terraform repos belong to the role itself.
KINDS = {("apt", "proxy"), ("raw", "hosted")}


def declared(inventory: str) -> tuple[list, list]:
    """(apt specs, raw repo names) from the nexus group vars."""
    with open(inventory) as f:
        gvars = yaml.safe_load(f)["all"]["children"]["nexus"]["vars"]
    apt = gvars["nexus_apt_repos"] + gvars["nexus_extra_apt_repos"]
    raw = gvars["nexus_artifact_repos"] + gvars["nexus_extra_artifact_repos"]
    return apt, [r["name"] for r in raw]


def request(apt: list, raw: list) -> str:
    password = os.environ["NEXUS_ADMIN_PASSWORD"].replace("\\", "\\\\").replace('"', '\\"')
    urls = ([f"{API}/repositories"]
            + [f"{API}/repositories/apt/proxy/{r['name']}" for r in apt]
            + [f"{API}/components?repository={name}" for name in raw])
    # Each answer is followed by a marker line; `fail` leaves out error bodies.
    return "\n".join([f'user = "admin:{password}"', "fail", "max-time = 30",
                      r'write-out = "\n@@ %{http_code} %{url_effective}\n"',
                      *(f'url = "{u}"' for u in urls)]) + "\n"


def answers(text: str) -> dict:
    """{path below API: parsed JSON, or None when the request failed}."""
    out, body = {}, []
    for line in text.splitlines():
        marker = re.match(r"^@@ (\d+) (\S+)$", line)
        if not marker:
            body.append(line)
            continue
        out[marker[2].removeprefix(API)] = json.loads("\n".join(body)) if marker[1] == "200" else None
        body = []
    if out.get("/repositories") is None:
        sys.exit("FAIL the live repository list could not be read (is the admin password right?)")
    return out


def verify(apt: list, raw: list, live: dict) -> list[str]:
    names = {r["name"] for r in live["/repositories"]}
    lines = []
    for spec in apt:
        got = live.get(f"/repositories/apt/proxy/{spec['name']}")
        if got is None:
            lines.append(f"FAIL apt repo {spec['name']} is declared but does not exist")
            continue
        want = (spec["remote_url"], spec["distribution"], bool(spec.get("flat", False)))
        have = (got["proxy"]["remoteUrl"], got["apt"]["distribution"], got["apt"]["flat"])
        lines.append(f"PASS apt repo {spec['name']} matches its spec" if want == have else
                     f"FAIL apt repo {spec['name']} (url, distribution, flat) should be {want}, is {have}")
    for name in raw:
        lines.append(f"PASS raw repo {name} exists" if name in names
                     else f"FAIL raw repo {name} is declared but does not exist")
    return lines


def report(apt: list, raw: list, live: dict) -> list[str]:
    known = {r["name"] for r in apt} | set(raw)
    orphans = [r["name"] for r in live["/repositories"]
               if (r["format"], r["type"]) in KINDS and r["name"] not in known]
    lines = [f"undeclared: {name}" for name in sorted(orphans)]
    for name in raw:
        got = live.get(f"/components?repository={name}")
        if got is None:
            lines.append(f"missing: {name}")
        elif not got["items"]:
            lines.append(f"empty: {name} (fill it with `make upload-artifacts`)")
    return lines or ["every live apt/raw repo is declared, and every declared raw repo has content"]


def main():
    mode, inventory = sys.argv[1:]
    apt, raw = declared(inventory)
    if mode == "request":
        print(request(apt, raw), end="")
        return
    print("\n".join({"verify": verify, "report": report}[mode](apt, raw, answers(sys.stdin.read()))))


if __name__ == "__main__":
    main()
