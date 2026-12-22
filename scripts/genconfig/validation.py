"""genconfig.validation — generic config schema validation (exits on error).

What a component's values MEAN is asserted by its own role, never here.
"""

import difflib
import sys

from .discovery import CORE, declared_fields, load_core
from .helpers import validate_cidr


def _reject_unknown_keys(svcs: dict, components: dict, core_blk: dict | None = None) -> None:
    """Every services.<c> key must be declared by the manifest. An undeclared key
    is read by nothing, so a typo would otherwise just silently lose its value.
    Disabled components are checked too; all offenders are reported at once."""
    problems = []

    def _check(blk, known: set, label: str):
        if not isinstance(blk, dict):
            return
        for key in blk:
            if key in known:
                continue
            close = difflib.get_close_matches(str(key), sorted(known), n=1)
            problems.append(f"{label}.{key}" + (f" (did you mean '{close[0]}'?)" if close else ""))

    _check(core_blk, declared_fields(load_core()["manifest"]["instances"][CORE]), CORE)
    for name, svc in svcs.items():
        instances = components[name]["manifest"]["instances"]
        if len(instances) == 1:
            (inst,) = instances.values()
            _check(svc, declared_fields(inst) | {"enabled"}, f"services.{name}")
        else:
            _check(svc, set(instances) | {"enabled"}, f"services.{name}")
            for iname, inst in instances.items():
                _check((svc or {}).get(iname), declared_fields(inst), f"services.{name}.{iname}")
    if problems:
        sys.exit(
            "Config error: keys not declared by the component's manifest "
            "(components/<name>/component.yml or ansible/core.yml, config.required/optional/defaults):\n  - "
            + "\n  - ".join(problems)
        )


def validate_schema(cfg: dict):
    """Validate config schema before generating any files. Exits on error."""
    infra = cfg.get("infrastructure", {})

    # Migration detector: singular 'network' key is no longer supported
    if "network" in infra:
        print(
            "ERROR: 'infrastructure.network' is no longer supported. "
            "Migrate to 'infrastructure.networks' (plural map). "
            "See config/sandbox.yml.example for the new schema.",
            file=sys.stderr,
        )
        sys.exit(1)

    # infrastructure.networks must exist and be a non-empty dict
    networks = infra.get("networks")
    if not networks or not isinstance(networks, dict):
        print(
            "ERROR: 'infrastructure.networks' must be a non-empty map of named networks.",
            file=sys.stderr,
        )
        sys.exit(1)

    # Each network entry must have bridge, cidr, gateway
    for name, net in networks.items():
        if not isinstance(net, dict):
            print(
                f"ERROR: infrastructure.networks.{name} must be a dict with bridge, cidr, gateway.",
                file=sys.stderr,
            )
            sys.exit(1)
        for required_field in ("bridge", "cidr", "gateway"):
            if required_field not in net:
                print(
                    f"ERROR: infrastructure.networks.{name} is missing required field '{required_field}'.",
                    file=sys.stderr,
                )
                sys.exit(1)
        validate_cidr(net["cidr"], f"infrastructure.networks.{name}.cidr")

    # Migration detector: old per-proxmox node field is no longer supported
    if cfg.get("infrastructure", {}).get("proxmox", {}).get("node"):
        sys.exit(
            "Config error: remove 'infrastructure.proxmox.node' — per-service node "
            "placement is now via 'node:' on each service. "
            "See docs/guides/cluster-setup.md for migration steps."
        )

    # infrastructure.nodes must exist and be a non-empty dict
    nodes = cfg.get("infrastructure", {}).get("nodes")
    if not nodes or not isinstance(nodes, dict):
        sys.exit("Config error: 'infrastructure.nodes' must be a non-empty map.")
    for node_name, node_cfg in nodes.items():
        if not node_cfg.get("ip"):
            sys.exit(f"Config error: 'infrastructure.nodes.{node_name}' is missing required 'ip:' field.")

    # Component-driven service validation: every services.<name> must be a
    # discovered component; enabled components get their manifest's per-instance
    # required-field checks. Disabled components need nothing beyond their key.
    from .discovery import discover_components
    components = getattr(validate_schema, "_components_override", None) or discover_components()
    svcs = cfg.get("services", {})
    for svc_name in svcs:
        if svc_name not in components:
            sys.exit(
                f"Config error: 'services.{svc_name}' has no component "
                f"(known: {', '.join(sorted(components))}). Ad-hoc hosts belong "
                f"under 'hosts:'; new services need a components/<name>/component.yml."
            )
    for name, comp in components.items():
        svc = svcs.get(name)
        if not isinstance(svc, dict) or not svc.get("enabled", False):
            continue
        instances = comp["manifest"]["instances"]
        single = len(instances) == 1
        for iname, inst in instances.items():
            blk = svc if single else svc.get(iname)
            label = f"services.{name}" if single else f"services.{name}.{iname}"
            if not isinstance(blk, dict):
                sys.exit(f"Config error: '{label}' is required when '{name}' is enabled.")
            icfg = inst.get("config") or {}
            defaults = icfg.get("defaults") or {}
            for req in icfg.get("required", []):
                if req not in blk and req not in defaults:
                    sys.exit(
                        f"Config error: '{label}' is missing required '{req}:' "
                        f"(declared by components/{name}/component.yml)."
                    )

    # Service node: walk — every leaf service must have a valid node: field
    node_keys = set(nodes.keys())

    def _check_service_node(service_dict, label):
        if not isinstance(service_dict, dict):
            return
        if "ip" in service_dict:
            # leaf service — require node:
            if "node" not in service_dict:
                sys.exit(f"Config error: service '{label}' is missing required 'node:' field.")
            if service_dict["node"] not in node_keys:
                sys.exit(
                    f"Config error: service '{label}' references node '{service_dict['node']}' "
                    f"which is not in 'infrastructure.nodes'. Valid nodes: {sorted(node_keys)}"
                )
        else:
            # nested — recurse
            for sub_key, sub_val in service_dict.items():
                if isinstance(sub_val, dict):
                    _check_service_node(sub_val, f"{label}.{sub_key}")

    for svc_name, svc_val in cfg.get("services", {}).items():
        _check_service_node(svc_val, svc_name)

    # default_network (if set) must reference a key in infrastructure.networks
    default_network = infra.get("default_network")
    if default_network is not None and default_network not in networks:
        print(
            f"ERROR: infrastructure.default_network '{default_network}' is not defined in "
            f"infrastructure.networks. Available networks: {list(networks.keys())}",
            file=sys.stderr,
        )
        sys.exit(1)

    # Stale gateway detector: scan all services for 'gateway' keys
    svcs = cfg.get("services", {}) or {}
    for svc_name, svc in svcs.items():
        if not isinstance(svc, dict):
            continue
        if "gateway" in svc:
            print(
                f"ERROR: Remove 'gateway:' from service '{svc_name}'. "
                f"Gateway is now defined in infrastructure.networks.<name>.gateway",
                file=sys.stderr,
            )
            sys.exit(1)
        # Check nested sub-dicts
        for subkey, sub in svc.items():
            if isinstance(sub, dict) and "gateway" in sub:
                print(
                    f"ERROR: Remove 'gateway:' from service '{svc_name}.{subkey}'. "
                    f"Gateway is now defined in infrastructure.networks.<name>.gateway",
                    file=sys.stderr,
                )
                sys.exit(1)

    # Last: the checks above give more specific messages for known stale keys.
    _reject_unknown_keys(svcs, components, cfg.get(CORE))
