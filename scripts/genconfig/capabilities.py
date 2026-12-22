"""genconfig.capabilities — capability-contract resolution (consumes/provides).

Dependencies between components are keyed by CAPABILITY, never component name —
a consumer cannot know whether its provider is public or private, one or many.

Manifest declarations (per instance):

  provides:
    - capability: s3.endpoint
      value: "http://{ip}:{port}"        # template over the instance's merged config
      value_tls: "https://{fqdn}:{port}" # used instead when the instance has tls: true
      priority: 10                        # optional tie-break for single-valued caps

  consumes:
    otelcol_s3_endpoint: {capability: s3.endpoint}            # hard
    otelcol_splunk_hec_url:                                       # optional
      capability: splunk.hec
      optional: true
      also_set: {otelcol_splunk_hec_enabled: true}  # flags set only on resolution

Templates are rendered by genconfig/render.py — the same engine as `vars:`.

Semantics (design record §5):
  - hard consume unresolved while the consumer is enabled  → validation error
  - optional consume unresolved → the var simply does not exist (roles gate on
    `is defined` or their defaults); no dummy values
  - many: true aggregates every enabled provider into a list; with
    unique_by: <key>, identical entries merge and two different entries under
    one key are an error naming both providers
  - two providers of a single-valued capability → error, unless priorities
    break the tie deliberately (highest wins)
  - dns.record is provided IMPLICITLY by every enabled instance with an ip
    (honouring dns:/dns_name:/dns_aliases:) — the reverse direction that lets
    the DNS component template its zone from whatever exists.

Re-convergence: the resolved provider set is snapshotted (gitignored state
file); when it changes, every consumer of a changed capability is stale and
the generator prints the re-run list.
"""

import json
import os
import sys

from .config import REPO_ROOT
from .discovery import component_order, enabled_components, instance_group
from .helpers import _derive_dns_records
from .render import InstanceContext, Unset, render_vars

IMPLICIT = "(implicit)"  # provider name of the per-instance dns.record entries

_STATE_FILE = os.path.join(REPO_ROOT, ".genconfig-capabilities.json")


def _provider_name(prov: dict) -> str:
    return prov["component"] if prov["component"] == prov["instance"] \
        else f"{prov['component']}.{prov['instance']}"


def _unique(provs: list, key: str, cap: str) -> list:
    """Provided maps, one per `key`. A component cannot name another one to share
    its entry, so identical declarations are legal; differing ones are not."""
    seen: dict = {}
    for prov in provs:
        value = prov["value"]
        if not isinstance(value, dict) or not value.get(key):
            sys.exit(f"Component error: {_provider_name(prov)} provides '{cap}' as {value!r}, "
                     f"but its consumer needs a map with '{key}'.")
        first = seen.setdefault(value[key], prov)
        if first["value"] != value:
            sys.exit(
                f"Config error: '{cap}' {key} '{value[key]}' has two different definitions:\n"
                f"  - {_provider_name(first)}: {first['value']}\n"
                f"  - {_provider_name(prov)}: {value}"
            )
    return [prov["value"] for prov in seen.values()]


def _render_provided(prov: dict, ctx: InstanceContext):
    template = prov.get("value")
    if ctx.blk.get("tls", False) and prov.get("value_tls"):
        template = prov["value_tls"]
    if template is None:
        sys.exit(f"Component error: provides entry {prov.get('capability')} in {ctx.where} has no value template.")
    try:
        return ctx.render(template)
    except Unset as e:
        sys.exit(
            f"Config error: {ctx.where} provides capability '{prov['capability']}' as "
            f"{template!r}, but '{e}' is not set."
        )


def build_providers(cfg: dict, components: dict) -> dict:
    """{capability: [{value, priority, component, instance}, ...]} for enabled components."""
    enabled = enabled_components(components, cfg)
    providers: dict = {}
    for name, comp in enabled.items():
        instances = comp["manifest"]["instances"]
        for iname, inst in instances.items():
            own_vars = render_vars(InstanceContext(cfg, comp, iname))
            ctx = InstanceContext(cfg, comp, iname, own_vars)
            for prov in inst.get("provides") or []:
                cap = prov.get("capability")
                if not cap:
                    sys.exit(f"Component error: provides entry without capability in {name}.{iname}.")
                providers.setdefault(cap, []).append({
                    "value": _render_provided(prov, ctx),
                    "priority": prov.get("priority", 0),
                    "component": name,
                    "instance": iname,
                })

    # Implicit reverse-direction capability: every enabled instance with an ip
    # provides its own dns.record (label/aliases logic shared with the mesh).
    svcs = cfg.get("services", {}) or {}
    enabled_svcs = {n: svcs[n] for n in enabled if n in svcs}
    for rec in _derive_dns_records(enabled_svcs):
        providers.setdefault("dns.record", []).append({
            "value": rec,  # {name, ip, ttl}
            "priority": 0,
            "component": IMPLICIT,
            "instance": rec["name"],
        })
    return providers


def resolve_consumes(cfg: dict, components: dict, providers: dict,
                     extra_consumes: dict | None = None) -> tuple[dict, dict, dict]:
    """Resolve every enabled instance's consumes (and core-level extra_consumes).

    Returns (group_vars, core_vars, sources):
      group_vars: {inventory_group: {var: value}}   (values may be lists for many:)
      core_vars:  {var: value} destined for all.vars
      sources:    {inventory_group (None for core): {var: provenance}}
    """
    enabled = enabled_components(components, cfg)

    def _resolve_one(var: str, spec: dict, consumer_label: str):
        cap = spec.get("capability")
        if not cap:
            sys.exit(f"Component error: consumes '{var}' in {consumer_label} has no capability.")
        provs = providers.get(cap, [])
        if spec.get("many"):
            if spec.get("unique_by"):
                return _unique(provs, spec["unique_by"], cap)
            return [p["value"] for p in provs] if provs else ([] if not spec.get("optional") else None)
        if not provs:
            if spec.get("optional"):
                return spec.get("default", None) if "default" in spec else None
            sys.exit(
                f"Config error: {consumer_label} requires capability '{cap}' ({var}) "
                f"but no enabled component provides it."
            )
        if len(provs) > 1:
            top = sorted(provs, key=lambda p: -p["priority"])
            if top[0]["priority"] == top[1]["priority"]:
                who = ", ".join(f"{p['component']}.{p['instance']}" for p in provs)
                sys.exit(
                    f"Config error: capability '{cap}' is single-valued but provided by "
                    f"{who} with equal priority — disable one or set distinct priorities."
                )
            return top[0]["value"]
        return provs[0]["value"]

    def _source(spec: dict) -> str:
        cap = spec["capability"]
        provs = providers.get(cap, [])
        if not provs:
            return f"{cap} ← no provider"
        if any(p["component"] == IMPLICIT for p in provs):
            return f"{cap} ← every enabled instance"
        if not spec.get("many"):
            provs = [max(provs, key=lambda p: p["priority"])]
        return f"{cap} ← " + ", ".join(dict.fromkeys(_provider_name(p) for p in provs))

    sources: dict = {}
    group_vars: dict = {}
    for name, comp in enabled.items():
        instances = comp["manifest"]["instances"]
        single = len(instances) == 1
        for iname, inst in instances.items():
            consumes = inst.get("consumes") or {}
            if not consumes:
                continue
            group = instance_group(name, iname, inst, single)
            for var, spec in consumes.items():
                val = _resolve_one(var, spec, f"components/{name} ({iname})")
                if val is None:
                    continue  # optional and unresolved: the var does not exist
                group_vars.setdefault(group, {})[var] = val
                sources.setdefault(group, {})[var] = _source(spec)
                for flag, flag_val in (spec.get("also_set") or {}).items():
                    group_vars[group][flag] = flag_val
                    sources[group][flag] = f"set because {spec['capability']} resolved"

    core_vars: dict = {}
    for var, spec in (extra_consumes or {}).items():
        val = _resolve_one(var, spec, "core (all.vars)")
        if val is not None:
            core_vars[var] = val
            sources.setdefault(None, {})[var] = _source(spec)
    return group_vars, core_vars, sources


def _snapshot_text(value) -> str:
    # Key order is not a change.
    return value if isinstance(value, str) else json.dumps(value, sort_keys=True)


def report_reconvergence(cfg: dict, components: dict, providers: dict) -> None:
    """Compare the provider set against the last snapshot; print the stale-consumer
    re-run list when a capability's provider set changed."""
    snapshot = {
        cap: sorted(f"{p['component']}.{p['instance']}:{_snapshot_text(p['value'])}" for p in provs)
        for cap, provs in providers.items()
    }
    previous = {}
    if os.path.exists(_STATE_FILE):
        try:
            with open(_STATE_FILE) as f:
                previous = json.load(f)
        except (json.JSONDecodeError, OSError):
            previous = {}

    changed = sorted(
        cap for cap in set(snapshot) | set(previous)
        if snapshot.get(cap) != previous.get(cap)
    )
    if changed and previous:
        enabled = enabled_components(components, cfg)
        stale: dict = {}
        for cap in changed:
            for name, comp in enabled.items():
                for iname, inst in comp["manifest"]["instances"].items():
                    for spec in (inst.get("consumes") or {}).values():
                        if spec.get("capability") == cap:
                            stale.setdefault(name, set()).add(cap)
        print("  RE-CONVERGE: capability provider set changed:")
        for cap in changed:
            print(f"    - {cap}")
        if stale:
            print("  Stale consumers — re-run their playbooks in this order (make ansible-<component>):")
            for name in sorted(stale, key=lambda n: component_order(enabled[n])):
                print(f"    - {name}  (consumes: {', '.join(sorted(stale[name]))})")
        print("  Hosts running the shared common role also re-read all.vars (make ansible-env).")

    with open(_STATE_FILE, "w") as f:
        json.dump(snapshot, f, indent=2, sort_keys=True)


# Consumed by the shared `common` role on every host — emitted into all.vars.
CORE_CONSUMES = {
    # Base URL of the apt caching proxy; "" (falsy) when no provider — the
    # common role then keeps upstream sources.
    "nexus_apt_proxy": {"capability": "apt.source", "optional": True, "default": ""},
    # Auth-log syslog forwarding target; absent when no log server exists.
    "common_log_server_address": {"capability": "syslog.target", "optional": True},
}
