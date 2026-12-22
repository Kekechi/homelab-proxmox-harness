"""genconfig.state_store — which component holds the Terraform state.

The core knows the capability (`s3.endpoint`), never the product: .envrc, .env.mk and
the loop scripts all resolve the store through here.
"""

import shlex

from .capabilities import _render_provided
from .discovery import component_order, instance_config, instance_group
from .helpers import _strip_prefix, resolve_network
from .render import InstanceContext, render_vars

CAPABILITY = "s3.endpoint"


def state_store(cfg: dict, components: dict) -> dict | None:
    """The configured provider of s3.endpoint, enabled ones first; None if there is none.

    A present but disabled provider still counts, so its .envrc entries can be filled
    in before it is switched on.
    """
    svcs = cfg.get("services", {}) or {}
    found = []
    for name, comp in components.items():
        if not isinstance(svcs.get(name), dict):
            continue
        instances = comp["manifest"]["instances"]
        for iname, inst in instances.items():
            for prov in inst.get("provides") or []:
                if prov.get("capability") == CAPABILITY:
                    rank = (not svcs[name].get("enabled", False), -prov.get("priority", 0), component_order(comp))
                    found.append((rank, name, comp, iname, inst, prov))
    if not found:
        return None
    _, name, comp, iname, inst, prov = min(found, key=lambda f: f[0])
    blk = instance_config(cfg, comp, iname)
    if not blk.get("ip"):
        return None
    own_vars = render_vars(InstanceContext(cfg, comp, iname))
    return {
        "component": name,
        "group": instance_group(name, iname, inst, len(comp["manifest"]["instances"]) == 1),
        "endpoint": _render_provided(prov, InstanceContext(cfg, comp, iname, own_vars)),
        "config": blk,
        "resources": {**(inst.get("resources") or {}), **(blk.get("resources") or {})},
    }


def shell_facts(cfg: dict, components: dict) -> str:
    """STORE_* assignments for the loop scripts (generate-configs.py --state-store)."""
    store = state_store(cfg, components)
    if store is None:
        raise SystemExit(f"Config error: no configured component provides '{CAPABILITY}'.")
    blk, res = store["config"], store["resources"]
    infra = cfg["infrastructure"]
    net = resolve_network(blk, infra["networks"], infra.get("default_network"), store["component"])
    facts = {
        "COMPONENT": store["component"], "GROUP": store["group"],
        "NODE": blk["node"], "IP": _strip_prefix(blk["ip"]), "HOSTNAME": blk["hostname"],
        "USER": blk.get("ansible_user", "root"), "MAC": blk.get("mac", ""),
        "BRIDGE": net["bridge"], "GATEWAY": net["gateway"], "CIDR": net["cidr"],
        "CORES": res["cores"], "MEMORY_MB": res["memory_mb"], "DISK_GB": res["disk_gb"],
    }
    return "".join(f"STORE_{k}={shlex.quote(str(v))}\n" for k, v in facts.items())
