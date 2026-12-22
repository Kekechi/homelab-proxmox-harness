#!/usr/bin/env python3
"""Update packages host by host, checking each component before moving on (`make update`).

Hosts go in component manifest order, hosts from the config's `hosts:` section last. After a
host changes, its component's verify.sh must pass or the run stops there. A host that is
switched off (the root CA, by design) is skipped and reported.

With --reboot, a host that needs a reboot gets one before its checks run.

Usage: python3 scripts/update.py [--reboot] [ENV] [HOST ...]
"""
import json
import os
import re
import subprocess
import sys
import tempfile
import time

import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
from genconfig.config import load_config  # noqa: E402
from genconfig.discovery import (  # noqa: E402
    component_order, discover_components, enabled_components, instance_group)

VERIFY_TRIES, VERIFY_DELAY = 6, 20  # a restarted service can need minutes to be ready
ANSIBLE = os.path.join(ROOT, "ansible")


def targets(env):
    """[(host, component dir or None)] in update order."""
    with open(os.path.join(ANSIBLE, "inventory", "hosts.yml")) as f:
        groups = yaml.safe_load(f)["all"]["children"]
    comps = enabled_components(discover_components(), load_config(env))
    out = []
    for comp in sorted(comps.values(), key=component_order):
        name, insts = comp["manifest"]["name"], comp["manifest"]["instances"]
        for iname, inst in insts.items():
            group = groups.pop(instance_group(name, iname, inst, len(insts) == 1), None) or {}
            out += [(h, name) for h in group.get("hosts") or {}]
    seen = {h for h, _ in out}
    out += [(h, None) for g in groups.values() for h in (g.get("hosts") or {}) if h not in seen]
    return out


def reachable(host):
    return subprocess.run(["ansible", host, "-i", "inventory/", "-m", "ansible.builtin.ping",
                           "-T", "10"], cwd=ANSIBLE, capture_output=True,
                          stdin=subprocess.DEVNULL).returncode == 0


def verify(component, env):
    """True, False, or None when the component ships no checks."""
    script = next((p for tree in ("components", "components.local")
                   if os.path.isfile(p := os.path.join(ROOT, tree, component, "verify.sh"))), None)
    if not script:
        return None
    for attempt in range(VERIFY_TRIES):
        if attempt:
            print(f"  not healthy yet, checking again in {VERIFY_DELAY}s", flush=True)
            time.sleep(VERIFY_DELAY)
        if subprocess.run(["bash", script], env={**os.environ, "ENV": env}).returncode == 0:
            return True
    return False


def main():
    args = [a for a in sys.argv[1:] if a != "--reboot"]
    allow_reboot = "--reboot" in sys.argv[1:]
    env, only = (args[0] if args else "sandbox"), args[1:]
    with open(os.path.join(ROOT, ".env.mk")) as f:
        generated = re.search(r"^ENV\s*:=\s*(\S+)", f.read(), re.M)
    if not generated or generated[1] != env:
        sys.exit(f"ERROR: generated files are not for '{env}'. Run: make configure ENV={env}")

    todo = targets(env)
    if unknown := set(only) - {h for h, _ in todo}:
        sys.exit(f"ERROR: not in the inventory: {', '.join(sorted(unknown))}")
    todo = [t for t in todo if not only or t[0] in only]

    summary, failed = [], False
    for host, component in todo:
        print(f"\n=== {host} ({component or 'no component'}) ===", flush=True)
        if not reachable(host):
            summary.append(f"{host}: NOT UPDATED, unreachable")
            continue
        with tempfile.TemporaryDirectory() as tmp:
            result_file = os.path.join(tmp, "result.json")
            rc = subprocess.run(["ansible-playbook", "-i", "inventory/", "playbooks/update.yml",
                                 "--limit", host, "-e", f"update_result_file={result_file}",
                                 "-e", f"update_allow_reboot={str(allow_reboot).lower()}"],
                                cwd=ANSIBLE).returncode
            if rc:
                summary.append(f"{host}: UPDATE FAILED")
                failed = True
                break
            with open(result_file) as f:
                result = json.load(f)
        changed = result["upgraded"] or result["restarted"] or result["rebooted"]
        notes = ["upgraded" if result["upgraded"] else "already up to date"]
        if result["restarted"]:
            notes.append("restarted " + ", ".join(result["restarted"]))
        if result["rebooted"]:
            notes.append("rebooted")
        if changed:
            ok = verify(component, env) if component else None
            notes.append({True: "checks passed", False: "CHECKS FAILED", None: "no checks exist"}[ok])
            failed = ok is False
        if result["reboot"]:
            notes.append("REBOOT NEEDED")
        summary.append(f"{host}: " + "; ".join(notes))
        if failed:
            break

    done = len(summary)
    summary += [f"{h}: not reached, the run stopped earlier" for h, _ in todo[done:]]
    print("\n=== update summary ===\n" + "\n".join(summary))
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
