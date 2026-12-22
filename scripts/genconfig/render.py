"""genconfig.render — the one template engine behind `vars:` and `provides:`.

A manifest template is a string with `{field}` references, resolved against one
component instance:

  {<field>}             any key of the instance's merged config (env over defaults)
  {ip} {ip_cidr}        bare address / address as configured
  {domain}              global domain_name
  {scheme} {host}       https-if-tls / fqdn-if-tls-else-bare-ip
  {network_cidr}        CIDR of the network the instance resolves to
  {<sibling>.<field>}   any of the above on another instance of the SAME component
  {vars.<name>}         in provides: only — one of the instance's own rendered `vars:`,
                        so a value it both uses and exports is derived once

A template that is exactly one reference passes the value through with its type
(bool, list, dict); anything else interpolates scalars into a string. There is
no expression language on purpose: the generator resolves facts, roles compute
policy (docs/design/component-self-config.md, decision 3).
"""

import re
import string
import sys

import yaml

from .discovery import CORE, declared_fields, env_block, instance_config
from .helpers import _strip_prefix, resolve_network

_WHOLE_REF = re.compile(r"^\{([^{}]+)\}$")
_PSEUDO_FIELDS = ("ip", "ip_cidr", "domain", "scheme", "host", "network_cidr")


class Unset(Exception):
    """A template references a declared field that has no value in this config."""


def _is_unset(value) -> bool:
    return value is None or value == ""


class InstanceContext:
    """Resolves template references for one component instance."""

    def __init__(self, cfg: dict, comp: dict, instance: str, own_vars: dict | None = None):
        self.own_vars = own_vars
        self.cfg = cfg
        self.comp = comp
        self.instance = instance
        self.instances = comp["manifest"]["instances"]
        self.name = comp["manifest"]["name"]
        self.where = f"{self.name}.{instance}"
        self.blk = instance_config(cfg, comp, instance)
        self.env_blk = env_block(cfg, comp, instance)

    def _pseudo(self, field: str):
        tls = bool(self.blk.get("tls", False))
        ip_cidr = self.blk.get("ip", "")
        if field == "ip":
            return _strip_prefix(ip_cidr)
        if field == "ip_cidr":
            return ip_cidr
        if field == "domain":
            return self.cfg.get("domain_name", "")
        if field == "scheme":
            return "https" if tls else "http"
        if field == "host":
            return self.blk.get("fqdn") if (tls and self.blk.get("fqdn")) else _strip_prefix(ip_cidr)
        infra = self.cfg.get("infrastructure", {})
        return resolve_network(self.blk, infra.get("networks", {}),
                               infra.get("default_network"), self.where)["cidr"]

    def lookup(self, ref: str):
        """Value of one reference. Raises Unset when a declared field has no
        value; exits when the reference cannot exist (a manifest typo)."""
        head, dot, rest = ref.partition(".")
        if dot and head == "vars" and self.own_vars is not None:
            if rest not in (self.instances[self.instance].get("vars") or {}):
                sys.exit(f"Component error: {{{ref}}} in {self.where} is not declared in its vars: map.")
            if rest not in self.own_vars:
                raise Unset(ref)
            return self.own_vars[rest]
        if dot:
            if head not in self.instances:
                sys.exit(
                    f"Component error: template reference {{{ref}}} in {self.where} names "
                    f"'{head}', which is not an instance of component '{self.name}'."
                )
            return InstanceContext(self.cfg, self.comp, head).lookup(rest)
        if ref in _PSEUDO_FIELDS:
            value = self._pseudo(ref)
        elif ref in self.blk or ref in declared_fields(self.instances[self.instance]):
            value = self.blk.get(ref)
        else:
            sys.exit(
                f"Component error: template reference {{{ref}}} in {self.where} is not a "
                f"config field declared by the manifest, nor one of "
                f"{'/'.join(_PSEUDO_FIELDS)}."
            )
        if _is_unset(value):
            raise Unset(ref)
        return value

    def source(self, ref: str) -> str:
        """Where the value behind a reference is set — for provenance comments."""
        head, dot, rest = ref.partition(".")
        if dot:
            return InstanceContext(self.cfg, self.comp, head).source(rest)
        path = CORE if self.comp["source"] == CORE else f"services.{self.name}"
        if len(self.instances) > 1:
            path += f".{self.instance}"
        if ref == "domain":
            return "domain_name"
        if ref == "network_cidr":
            net = self.blk.get("network") or self.cfg["infrastructure"].get("default_network")
            return f"infrastructure.networks.{net}.cidr"
        if ref == "scheme":
            return f"{path}.tls"
        if ref == "host":
            return f"{path}.{'fqdn' if self.blk.get('tls') and self.blk.get('fqdn') else 'ip'}"
        field = "ip" if ref == "ip_cidr" else ref
        if field not in self.env_blk:
            return f"{path}.{field} (manifest default)"
        env, icfg = self.env_blk[field], self.instances[self.instance].get("config") or {}
        if isinstance(env, dict) and isinstance((icfg.get("defaults") or {}).get(field), dict):
            return f"{path}.{field}.{{{','.join(env)}}} over the manifest default"
        return f"{path}.{field}"

    def render(self, template):
        """Render one manifest template (see module docstring)."""
        if not isinstance(template, str):
            sys.exit(
                f"Component error: template {template!r} in {self.where} must be a string. "
                f"Constants belong in the role's defaults, not the manifest."
            )
        whole = _WHOLE_REF.match(template)
        if whole:
            return self.lookup(whole.group(1))
        out = []
        try:
            parts = list(string.Formatter().parse(template))
        except ValueError as e:
            sys.exit(f"Component error: malformed template {template!r} in {self.where}: {e}.")
        for literal, ref, spec, conversion in parts:
            out.append(literal)
            if ref is None:
                continue
            if spec or conversion or not ref:
                sys.exit(
                    f"Component error: template {template!r} in {self.where} — only plain "
                    f"{{field}} references are supported."
                )
            value = self.lookup(ref)
            if isinstance(value, (list, dict)):
                sys.exit(
                    f"Component error: template {template!r} in {self.where} interpolates "
                    f"{{{ref}}}, a {type(value).__name__}; lists and maps only pass through whole."
                )
            out.append(str(value))
        return "".join(out)


def render_vars(ctx: InstanceContext) -> dict:
    """{role var: value} from the instance's `vars:` map. A var whose template
    references an unset optional field does not exist (role defaults apply)."""
    out = {}
    for var, template in (ctx.instances[ctx.instance].get("vars") or {}).items():
        try:
            out[var] = ctx.render(template)
        except Unset:
            continue
    return out


def var_sources(ctx: InstanceContext) -> dict:
    """{role var: provenance} for the instance's `vars:` map."""
    out = {}
    for var, template in (ctx.instances[ctx.instance].get("vars") or {}).items():
        refs = [ref for _, ref, _, _ in string.Formatter().parse(template) if ref]
        out[var] = ", ".join(dict.fromkeys(ctx.source(ref) for ref in refs))
    return out


# --- YAML serialization of rendered values -----------------------------------

def _scalar(value, plain: bool = False) -> str:
    """One YAML scalar. Strings are double-quoted; `plain` drops the quotes
    whenever YAML would still read the text back as the same string."""
    style = '"' if isinstance(value, str) and not plain else None
    text = yaml.safe_dump(value, default_style=style, width=float("inf"))
    return text.removesuffix("\n").removesuffix("\n...")


def _flow(value) -> str:
    if isinstance(value, dict):
        return "{" + ", ".join(f"{_scalar(k, plain=True)}: {_flow(v)}" for k, v in value.items()) + "}"
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(_flow(v) for v in value) + "]"
    return _scalar(value)


def yaml_var(name: str, value, indent: int, plain: bool = False, source: str = "") -> list[str]:
    """`name: value` as YAML lines; a list gets one flow-style item per line.
    `source` becomes a trailing provenance comment on the key's line."""
    pad = " " * indent
    note = f"  # {source}" if source else ""
    if isinstance(value, list) and value:
        return [f"{pad}{name}:{note}"] + [f"{pad}  - {_flow(item)}" for item in value]
    if isinstance(value, (list, dict)):
        return [f"{pad}{name}: {_flow(value)}{note}"]
    return [f"{pad}{name}: {_scalar(value, plain)}{note}"]
