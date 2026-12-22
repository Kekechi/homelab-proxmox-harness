#!/usr/bin/env python3
"""
test-generator.py — Comprehensive tests for generate-configs.py

Tests are grouped into:
  - Validation errors (generator must exit 1 with a clear message)
  - Output content (generator must produce correct tfvars / inventory / ansible.cfg)

Usage:
  python3 scripts/test-generator.py
  python3 scripts/test-generator.py -v        # verbose
"""

import sys
import os
import importlib.util
import io
import unittest

# ---------------------------------------------------------------------------
# Load the generator module without running main()
# ---------------------------------------------------------------------------

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GEN_PATH  = os.path.join(REPO_ROOT, "scripts", "generate-configs.py")

spec = importlib.util.spec_from_file_location("gen", GEN_PATH)
gen  = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gen)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

BASE_INFRA = {
    "proxmox": {"ip": "10.0.0.1", "port": 8006, "insecure": True},
    "nodes": {
        "pve": {"ip": "10.0.0.1"},
    },
    "networks": {
        "lab": {
            "bridge": "lab",
            "cidr":    "10.10.40.0/24",
            "gateway": "10.10.40.1",
            "vlan_id": None,
        }
    },
    "default_network": "lab",
    "storage": {
        "datastore_id":           "local-lvm",
        "cloudinit_datastore_id": "local",
        "lxc_template_file_id":   "local:vztmpl/debian-12.tar.xz",
    },
}

BASE_TERRAFORM = {
    "pool_id":            "sandbox",
    "vm_id_range_start":  200,
    "clone_template_id":  0,
    "state_bucket":       "tfstate-sandbox",
}

BASE_SSH = {
    "public_key":   "ssh-ed25519 AAAA test-key",
    "default_user": "ubuntu",
}

BASE_STORE = {
    "enabled":      True,
    "network":      "lab",
    "node":         "pve",
    "ip":           "10.10.40.5",
    "port":         9000,
    "ansible_user": "root",
    "hostname":     "object-store",
    "fqdn":         "object-store.example.com",
    "tls":          False,
}

BASE_PKI = {
    "enabled": True,
    "root_ca": {
        "node":                  "pve",
        "ip":                    "10.10.40.10/24",
        "vm_id":                 201,
        "ansible_user":          "debian",
        "hostname":              "root-ca",
        "cloud_init_template_id": 9000,
    },
    "issuing_ca": {
        "node":                  "pve",
        "ip":                    "10.10.40.11/24",
        "ct_id":                 202,
        "ansible_user":          "root",
        "hostname":              "issuing-ca",
    },
}

BASE_DNS = {
    "enabled": True,
    "auth": {
        "node":         "pve",
        "ip":           "10.10.40.12/24",
        "ct_id":        203,
        "ansible_user": "root",
        "hostname":     "dns-auth",
    },
    "dist": {
        "node":         "pve",
        "ip":           "10.10.40.13/24",
        "ct_id":        204,
        "ansible_user": "root",
        "hostname":     "dns-dist",
        "client_cidrs": ["10.10.10.0/24"],
    },
}


BASE_NEXUS = {
    "enabled":      True,
    "node":         "pve",
    "ip":           "10.10.40.14/24",
    "ct_id":        205,
    "ansible_user": "root",
    "hostname":     "nexus",
    "network":      "lab",
    # the IaC-required repo set (the nexus role asserts it)
    "apt_proxy_repos": [
        {"name": "apt-proxy-trixie", "remote_url": "http://deb.example.org/debian", "distribution": "trixie"},
        {"name": "apt-proxy-trixie-security", "remote_url": "http://sec.example.org/debian-security", "distribution": "trixie-security"},
        {"name": "apt-proxy-trixie-updates", "remote_url": "http://deb.example.org/debian", "distribution": "trixie-updates"},
        {"name": "apt-proxy-smallstep", "remote_url": "https://pkg.example.org/stable/debian", "distribution": "debs", "flat": True},
        {"name": "apt-proxy-powerdns-auth-50", "remote_url": "https://repo.example.org/debian", "distribution": "trixie-auth-50"},
        {"name": "apt-proxy-powerdns-rec-54", "remote_url": "https://repo.example.org/debian", "distribution": "trixie-rec-54"},
        {"name": "apt-proxy-dnsdist-21", "remote_url": "https://repo.example.org/debian", "distribution": "trixie-dnsdist-21"},
    ],
}


def make_cfg(*, infra=None, services=None, extra=None):
    """Build a minimal valid config dict."""
    import copy
    cfg = {
        "environment":  "sandbox",
        "domain_name":  "test.example.com",
        "ssh":          BASE_SSH,
        "infrastructure": copy.deepcopy(infra if infra is not None else BASE_INFRA),
        "terraform":    BASE_TERRAFORM,
        "services":     copy.deepcopy(services if services is not None else {
            "object_store": BASE_STORE,
            "pki":   BASE_PKI,
            "dns":   BASE_DNS,
            "nexus": BASE_NEXUS,
        }),
    }
    if extra:
        cfg.update(extra)
    return cfg


def assert_exits(test_case, cfg, expected_fragment=None):
    """Assert that validate_schema or a gen_* call exits with code 1.

    Captures stderr and optionally checks for a string fragment in the error message.
    """
    old_stderr = sys.stderr
    sys.stderr = buf = io.StringIO()
    try:
        with test_case.assertRaises(SystemExit) as cm:
            gen.validate_schema(cfg)
    finally:
        sys.stderr = old_stderr
    test_case.assertEqual(cm.exception.code, 1, "Expected exit code 1")
    if expected_fragment:
        err = buf.getvalue()
        test_case.assertIn(
            expected_fragment, err,
            f"Expected {expected_fragment!r} in stderr.\nGot: {err!r}",
        )


def silence_stderr(fn):
    """Run fn with stderr suppressed (for expected-error gen_* calls)."""
    old_stderr = sys.stderr
    sys.stderr = io.StringIO()
    try:
        return fn()
    finally:
        sys.stderr = old_stderr


# ---------------------------------------------------------------------------
# Validation error tests
# ---------------------------------------------------------------------------

class TestValidationErrors(unittest.TestCase):

    def test_old_schema_singular_network(self):
        """Migration detector: infrastructure.network (singular) → hard error."""
        cfg = make_cfg()
        cfg["infrastructure"]["network"] = {"bridge": "lab", "cidr": "10.0.0.0/24", "gateway": "10.0.0.1"}
        assert_exits(self, cfg, "infrastructure.network' is no longer supported")

    def test_missing_networks_key(self):
        """No infrastructure.networks key → hard error."""
        cfg = make_cfg()
        del cfg["infrastructure"]["networks"]
        assert_exits(self, cfg, "infrastructure.networks")

    def test_empty_networks_dict(self):
        """infrastructure.networks: {} → hard error."""
        cfg = make_cfg()
        cfg["infrastructure"]["networks"] = {}
        assert_exits(self, cfg, "infrastructure.networks")

    def test_network_missing_bridge(self):
        """Network entry missing 'bridge' field → hard error."""
        cfg = make_cfg()
        del cfg["infrastructure"]["networks"]["lab"]["bridge"]
        assert_exits(self, cfg, "missing required field 'bridge'")

    def test_network_missing_cidr(self):
        """Network entry missing 'cidr' field → hard error."""
        cfg = make_cfg()
        del cfg["infrastructure"]["networks"]["lab"]["cidr"]
        assert_exits(self, cfg, "missing required field 'cidr'")

    def test_network_missing_gateway(self):
        """Network entry missing 'gateway' field → hard error."""
        cfg = make_cfg()
        del cfg["infrastructure"]["networks"]["lab"]["gateway"]
        assert_exits(self, cfg, "missing required field 'gateway'")

    def test_network_cidr_bare_ip(self):
        """Bare IP (no prefix) in network cidr → hard error."""
        cfg = make_cfg()
        cfg["infrastructure"]["networks"]["lab"]["cidr"] = "10.10.40.0"
        assert_exits(self, cfg, "CIDR notation")

    def test_default_network_nonexistent(self):
        """default_network references a network not in infrastructure.networks → hard error."""
        cfg = make_cfg()
        cfg["infrastructure"]["default_network"] = "nonexistent"
        assert_exits(self, cfg, "default_network 'nonexistent' is not defined")

    def test_service_network_nonexistent(self):
        """Service references a network not defined in infrastructure.networks → hard error."""
        cfg = make_cfg()
        cfg["infrastructure"]["default_network"] = None
        cfg["services"]["object_store"]["network"] = "nonexistent"
        # validate_schema passes (no stale gateway); resolve_network in gen_* would catch it
        # but we test via resolve_network directly
        old_stderr = sys.stderr
        sys.stderr = io.StringIO()
        try:
            with self.assertRaises(SystemExit) as cm:
                gen.resolve_network(
                    {"network": "nonexistent"},
                    cfg["infrastructure"]["networks"],
                    None,
                    "object_store",
                )
        finally:
            sys.stderr = old_stderr
        self.assertEqual(cm.exception.code, 1)

    def test_service_missing_network_no_default(self):
        """Service has no 'network:' field and no default_network → hard error."""
        cfg = make_cfg()
        cfg["infrastructure"]["default_network"] = None
        del cfg["services"]["object_store"]["network"]
        old_stderr = sys.stderr
        sys.stderr = io.StringIO()
        try:
            with self.assertRaises(SystemExit) as cm:
                gen.resolve_network(
                    cfg["services"]["object_store"],
                    cfg["infrastructure"]["networks"],
                    None,
                    "object_store",
                )
        finally:
            sys.stderr = old_stderr
        self.assertEqual(cm.exception.code, 1)

    def test_stale_gateway_flat_service(self):
        """Flat service with 'gateway:' key → hard error."""
        cfg = make_cfg()
        cfg["services"]["object_store"]["gateway"] = "10.10.40.1"
        assert_exits(self, cfg, "Remove 'gateway:' from service 'object_store'")

    def test_stale_gateway_nested_service(self):
        """Nested service sub-dict with 'gateway:' key → hard error."""
        cfg = make_cfg()
        cfg["services"]["pki"]["root_ca"]["gateway"] = "10.10.40.1"
        assert_exits(self, cfg, "Remove 'gateway:' from service 'pki.root_ca'")

    def test_stale_gateway_nested_dns(self):
        """DNS nested sub-dict with 'gateway:' key → hard error."""
        cfg = make_cfg()
        cfg["services"]["dns"]["auth"]["gateway"] = "10.10.40.1"
        assert_exits(self, cfg, "Remove 'gateway:' from service 'dns.auth'")


# ---------------------------------------------------------------------------
# tfvars output content tests
# ---------------------------------------------------------------------------

class TestTfvarsOutput(unittest.TestCase):

    def _tfvars(self, cfg):
        return gen.gen_tfvars(cfg, "sandbox")

    def _entry(self, out, svc_key):
        """Extract one services-map entry block, whitespace-normalized for assertions."""
        import re
        lines = out.splitlines()
        start = next(i for i, l in enumerate(lines) if l.startswith(f"  {svc_key} = {{"))
        end = next(i for i in range(start, len(lines)) if lines[i] == "  }")
        return "\n".join(re.sub(r"\s+", " ", l).strip() for l in lines[start:end + 1])

    def test_enabled_services_present_in_map(self):
        """Every enabled service appears as a services-map entry."""
        out = self._tfvars(make_cfg())
        for svc_key in ("root_ca", "issuing_ca", "dns_auth", "dns_dist", "nexus"):
            self.assertIn(f"  {svc_key} = {{", out, f"Missing map entry: {svc_key}")

    def test_disabled_service_absent_from_map(self):
        """A service without enabled: true is absent from the services map."""
        import copy
        services = {
            "object_store": BASE_STORE,
            "pki":   copy.deepcopy(BASE_PKI),
            "dns":   BASE_DNS,
            "nexus": BASE_NEXUS,
        }
        services["pki"]["enabled"] = False
        out = self._tfvars(make_cfg(services=services))
        self.assertNotIn("root_ca = {", out)
        self.assertNotIn("issuing_ca = {", out)
        self.assertIn("dns_auth = {", out)

    def test_global_bridge_not_emitted(self):
        """No top-level 'bridge =' var — bridge lives inside each map entry."""
        out = self._tfvars(make_cfg())
        for line in out.splitlines():
            self.assertFalse(
                line.startswith("bridge ") or line.startswith("bridge="),
                f"Found a top-level 'bridge =' line: {line!r}",
            )

    def test_vlan_id_not_emitted(self):
        """vlan_id must NOT appear in tfvars (hardcoded null in main.tf)."""
        out = self._tfvars(make_cfg())
        self.assertNotIn("vlan_id", out)

    def test_network_cidr_not_emitted(self):
        """network_cidr must NOT appear in tfvars."""
        out = self._tfvars(make_cfg())
        self.assertNotIn("network_cidr", out)

    def test_gateway_sourced_from_network(self):
        """Gateway values must come from network definition, not service dict."""
        cfg = make_cfg()
        cfg["infrastructure"]["networks"]["lab"]["gateway"] = "10.10.40.254"
        out = self._tfvars(cfg)
        for svc_key in ("root_ca", "issuing_ca", "dns_auth", "dns_dist"):
            entry = self._entry(out, svc_key)
            self.assertIn('ipv4_gateway = "10.10.40.254"', entry,
                          f"{svc_key} gateway not sourced from network")

    def test_multi_network_bridge_per_service(self):
        """Services on different networks emit the correct bridge per service."""
        import copy
        cfg = make_cfg()
        cfg["infrastructure"]["networks"]["lan"] = {
            "bridge":  "lan",
            "cidr":    "10.10.10.0/24",
            "gateway": "10.10.10.1",
            "vlan_id": None,
        }
        cfg["infrastructure"]["default_network"] = None
        cfg["services"]["pki"]["root_ca"]["network"]    = "lab"
        cfg["services"]["pki"]["issuing_ca"]["network"] = "lab"
        cfg["services"]["dns"]["auth"]["network"]       = "lab"
        cfg["services"]["dns"]["dist"]["network"]       = "lan"
        cfg["services"]["object_store"]["network"]             = "lab"

        out = self._tfvars(cfg)
        dist = self._entry(out, "dns_dist")
        self.assertIn('bridge = "lan"', dist)
        self.assertIn('ipv4_gateway = "10.10.10.1"', dist)
        auth = self._entry(out, "dns_auth")
        self.assertIn('bridge = "lab"', auth)
        self.assertIn('ipv4_gateway = "10.10.40.1"', auth)
        self.assertIn('bridge = "lab"', self._entry(out, "root_ca"))
        self.assertIn('bridge = "lab"', self._entry(out, "issuing_ca"))

    def test_sparse_absent_component_is_valid(self):
        """A component absent from services: is simply disabled — valid config."""
        cfg = make_cfg(services={"object_store": BASE_STORE, "pki": BASE_PKI, "nexus": BASE_NEXUS})
        silence_stderr(lambda: gen.validate_schema(cfg))  # must not exit
        out = self._tfvars(cfg)
        self.assertNotIn("dns_auth = {", out)
        self.assertNotIn("dns_dist = {", out)

    def test_unknown_service_rejected(self):
        """services.<name> with no component directory is a hard error."""
        cfg = make_cfg()
        cfg["services"]["mystery_box"] = {"enabled": True, "node": "pve", "ip": "10.10.40.99"}
        with self.assertRaises(SystemExit) as cm:
            silence_stderr(lambda: gen.validate_schema(cfg))
        self.assertIn("mystery_box", str(cm.exception.code))

    def test_enabled_component_missing_required_field(self):
        """An enabled component missing a manifest-required field is rejected."""
        import copy
        cfg = make_cfg()
        del cfg["services"]["nexus"]["ct_id"]
        with self.assertRaises(SystemExit) as cm:
            silence_stderr(lambda: gen.validate_schema(cfg))
        self.assertIn("ct_id", str(cm.exception.code))


# ---------------------------------------------------------------------------
# Inventory output tests
# ---------------------------------------------------------------------------

class TestInventoryOutput(unittest.TestCase):

    def _inv(self, cfg):
        return gen.gen_inventory(cfg, "sandbox")

    def _dist_vars(self, cfg):
        import yaml
        return yaml.safe_load(self._inv(cfg))["all"]["children"]["dns_dist"]["vars"]

    def test_dns_dist_gets_acl_inputs(self):
        """The generator hands over facts; the role computes the ACL from them."""
        v = self._dist_vars(make_cfg())
        self.assertEqual(v["pdns_dnsdist_network_cidr"], "10.10.40.0/24")
        self.assertEqual(v["pdns_dnsdist_client_cidrs"], ["10.10.10.0/24"])
        self.assertEqual(v["pdns_recursor_address"], "10.10.40.12")  # sibling instance
        self.assertNotIn("pdns_dnsdist_acl_cidrs", v)

    def test_dns_dist_network_cidr_follows_its_network(self):
        """{network_cidr} is dns.dist's own network, not the default one."""
        cfg = make_cfg()
        cfg["infrastructure"]["networks"]["lan"] = {
            "bridge": "lan", "cidr": "10.10.10.0/24", "gateway": "10.10.10.1", "vlan_id": None}
        cfg["services"]["dns"]["dist"]["network"] = "lan"
        self.assertEqual(self._dist_vars(cfg)["pdns_dnsdist_network_cidr"], "10.10.10.0/24")

    def test_dns_dist_no_client_cidrs(self):
        """client_cidrs omitted -> the manifest default (empty list), still emitted."""
        cfg = make_cfg()
        del cfg["services"]["dns"]["dist"]["client_cidrs"]
        self.assertEqual(self._dist_vars(cfg)["pdns_dnsdist_client_cidrs"], [])

    def test_sparse_no_dns_no_dns_groups(self):
        """Config without dns section → no dns_auth or dns_dist groups in inventory."""
        import copy
        cfg = make_cfg(services={"object_store": BASE_STORE, "pki": BASE_PKI})
        out = self._inv(cfg)
        self.assertNotIn("dns_auth", out)
        self.assertNotIn("dns_dist", out)

    def test_sparse_no_pki_no_pki_groups(self):
        """Config without pki section → no pki_ groups in inventory."""
        import copy
        dns = copy.deepcopy(BASE_DNS)
        cfg = make_cfg(services={"object_store": BASE_STORE, "dns": dns})
        out = self._inv(cfg)
        self.assertNotIn("pki_root_ca", out)
        self.assertNotIn("pki_issuing_ca", out)


# ---------------------------------------------------------------------------
# resolve_network helper tests
# ---------------------------------------------------------------------------

class TestResolveNetwork(unittest.TestCase):

    NETWORKS = {
        "lab": {"bridge": "lab", "cidr": "10.10.40.0/24", "gateway": "10.10.40.1"},
        "lan": {"bridge": "lan", "cidr": "10.10.10.0/24", "gateway": "10.10.10.1"},
    }

    def test_explicit_network_field(self):
        """Explicit 'network:' field → returns correct network dict."""
        result = gen.resolve_network({"network": "lan"}, self.NETWORKS, "lab", "test.svc")
        self.assertEqual(result["bridge"], "lan")

    def test_default_network_fallback(self):
        """No 'network:' field + default_network → uses default."""
        result = gen.resolve_network({}, self.NETWORKS, "lab", "test.svc")
        self.assertEqual(result["bridge"], "lab")

    def test_explicit_overrides_default(self):
        """Explicit 'network:' overrides default_network."""
        result = gen.resolve_network({"network": "lan"}, self.NETWORKS, "lab", "test.svc")
        self.assertEqual(result["bridge"], "lan")

    def test_unknown_network_exits(self):
        """Unknown 'network:' value → exits 1."""
        old_stderr = sys.stderr
        sys.stderr = io.StringIO()
        try:
            with self.assertRaises(SystemExit) as cm:
                gen.resolve_network({"network": "nonexistent"}, self.NETWORKS, "lab", "test.svc")
        finally:
            sys.stderr = old_stderr
        self.assertEqual(cm.exception.code, 1)

    def test_no_network_no_default_exits(self):
        """No 'network:' field + no default_network → exits 1."""
        old_stderr = sys.stderr
        sys.stderr = io.StringIO()
        try:
            with self.assertRaises(SystemExit) as cm:
                gen.resolve_network({}, self.NETWORKS, None, "test.svc")
        finally:
            sys.stderr = old_stderr
        self.assertEqual(cm.exception.code, 1)


# ---------------------------------------------------------------------------
# DNS record derivation tests
# ---------------------------------------------------------------------------

class TestDeriveDnsRecords(unittest.TestCase):

    def test_dns_aliases_emit_extra_records(self):
        """dns_aliases on a nested service adds records at the same IP."""
        import copy
        pki = copy.deepcopy(BASE_PKI)
        pki["issuing_ca"]["dns_aliases"] = ["ca"]
        records = gen._derive_dns_records({"pki": pki})
        by_name = {r["name"]: r for r in records}
        self.assertIn("issuing-ca", by_name)  # primary label kept
        self.assertIn("ca", by_name)          # alias added
        self.assertEqual(by_name["ca"]["ip"], by_name["issuing-ca"]["ip"])

    def test_dns_false_suppresses_aliases_too(self):
        """dns: false removes the host AND its aliases from records."""
        svc = {"web": {"ip": "10.0.0.9", "dns": False, "dns_aliases": ["www"], "node": "pve"}}
        records = gen._derive_dns_records(svc)
        self.assertEqual(records, [])


# ---------------------------------------------------------------------------
# Capability resolution tests
# ---------------------------------------------------------------------------

class TestCapabilities(unittest.TestCase):

    def _resolved(self, cfg):
        components = gen.discover_components()
        core = gen.load_core()
        providers = gen.build_providers(cfg, components, core)
        return gen.resolve_consumes(cfg, components, providers, core)[:2]

    def test_hard_consume_missing_provider_errors(self):
        """log_server enabled without a store (s3.endpoint) → validation error."""
        import copy
        services = {
            "object_store": copy.deepcopy(BASE_STORE),
            "pki": BASE_PKI, "dns": BASE_DNS, "nexus": BASE_NEXUS,
            "log_server": {"enabled": True, "node": "pve", "ip": "10.10.40.16/24",
                           "ct_id": 206, "ansible_user": "root", "hostname": "log-server"},
        }
        services["object_store"]["enabled"] = False
        cfg = make_cfg(services=services)
        with self.assertRaises(SystemExit) as cm:
            silence_stderr(lambda: self._resolved(cfg))
        self.assertIn("s3.endpoint", str(cm.exception.code))

    def test_optional_consume_absent_provider_no_var(self):
        """pki disabled → rustfs_ca_url does not exist (no dummy value)."""
        import copy
        services = {
            "object_store": BASE_STORE,
            "pki": copy.deepcopy(BASE_PKI),
            "dns": BASE_DNS, "nexus": BASE_NEXUS,
        }
        services["pki"]["enabled"] = False
        cfg = make_cfg(services=services)
        group_vars, _ = self._resolved(cfg)
        self.assertNotIn("rustfs_ca_url", group_vars.get("object_store", {}))

    def test_optional_consume_present_provider_resolves(self):
        """pki enabled → object_store/nexus consume ca.url."""
        cfg = make_cfg()
        group_vars, _ = self._resolved(cfg)
        self.assertEqual(group_vars["object_store"]["rustfs_ca_url"], "https://ca.test.example.com")
        self.assertEqual(group_vars["nexus"]["nexus_ca_url"], "https://ca.test.example.com")

    def test_many_aggregates_dns_records(self):
        """dns_auth consumes dns.record (many) — every enabled instance appears."""
        cfg = make_cfg()
        group_vars, _ = self._resolved(cfg)
        names = {r["name"] for r in group_vars["dns_auth"]["dns_records"]}
        self.assertIn("object-store", names)
        self.assertIn("nexus", names)
        self.assertIn("root-ca", names)

    def test_also_set_flag_only_when_resolved(self):
        """dnstap flag set only when a syslog.target provider exists."""
        import copy
        cfg = make_cfg()  # no log_server in default fixture
        group_vars, _ = self._resolved(cfg)
        self.assertNotIn("pdns_dnsdist_dnstap_enabled", group_vars.get("dns_dist", {}))
        services = copy.deepcopy(cfg["services"])
        services["log_server"] = {"enabled": True, "node": "pve", "ip": "10.10.40.16/24",
                                  "ct_id": 206, "ansible_user": "root", "hostname": "log-server"}
        cfg2 = make_cfg(services=services)
        group_vars2, core_vars2 = self._resolved(cfg2)
        self.assertTrue(group_vars2["dns_dist"]["pdns_dnsdist_dnstap_enabled"])
        self.assertEqual(core_vars2["common_log_server_address"], "10.10.40.16")

    def test_core_apt_source_default_empty(self):
        """nexus disabled → nexus_apt_proxy defaults to "" (falsy) in all.vars."""
        import copy
        services = {"object_store": BASE_STORE, "pki": BASE_PKI, "dns": BASE_DNS,
                    "nexus": copy.deepcopy(BASE_NEXUS)}
        services["nexus"]["enabled"] = False
        cfg = make_cfg(services=services)
        _, core_vars = self._resolved(cfg)
        self.assertEqual(core_vars["nexus_apt_proxy"], "")

# ---------------------------------------------------------------------------
# Self-config engine (manifest vars: -> role vars) tests
# ---------------------------------------------------------------------------

def make_component(vars_a, *, config_a=None, provides_a=None):
    """Synthetic two-instance component — the engine must know no real names."""
    return {"widget": {"dir": "", "source": "public", "manifest": {
        "name": "widget",
        "instances": {
            "a": {"kind": "lxc", "vars": vars_a, "provides": provides_a or [],
                  "config": config_a or {"required": ["node", "ip"],
                                         "optional": ["fqdn", "tls", "items", "opts"],
                                         "defaults": {"port": 9000}}},
            "b": {"kind": "lxc", "config": {"required": ["node", "ip"], "optional": ["fqdn"]}},
        },
    }}}


class TestSelfConfigEngine(unittest.TestCase):

    BLK = {"enabled": True,
           "a": {"node": "pve", "ip": "10.10.40.30/24"},
           "b": {"node": "pve", "ip": "10.10.40.31/24"}}

    def _render(self, vars_a, **fields):
        import copy
        svc = copy.deepcopy(self.BLK)
        svc["a"].update(fields)
        comps = make_component(vars_a)
        ctx = gen.InstanceContext(make_cfg(services={"widget": svc}), comps["widget"], "a")
        return gen.render_vars(ctx)

    def test_whole_reference_keeps_type(self):
        out = self._render(
            {"w_tls": "{tls}", "w_items": "{items}", "w_opts": "{opts}", "w_port": "{port}"},
            tls=True, items=["x", {"n": 1}], opts={"k": False})
        self.assertEqual(out, {"w_tls": True, "w_items": ["x", {"n": 1}],
                               "w_opts": {"k": False}, "w_port": 9000})

    def test_false_and_empty_list_are_values(self):
        out = self._render({"w_tls": "{tls}", "w_items": "{items}"}, tls=False, items=[])
        self.assertEqual(out, {"w_tls": False, "w_items": []})

    def test_interpolation_and_pseudo_fields(self):
        out = self._render({
            "url": "{scheme}://{host}:{port}", "bare": "{ip}", "cidr": "{ip_cidr}",
            "name": "a.{domain}", "net": "{network_cidr}", "peer": "{b.ip}",
        }, tls=True, fqdn="a.example.com")
        self.assertEqual(out, {
            "url": "https://a.example.com:9000", "bare": "10.10.40.30",
            "cidr": "10.10.40.30/24", "name": "a.test.example.com",
            "net": "10.10.40.0/24", "peer": "10.10.40.31"})

    def test_unset_optional_field_yields_no_var(self):
        self.assertEqual(self._render({"w": "{fqdn}", "x": "{b.fqdn}", "y": "u-{fqdn}"}), {})

    def test_manifest_mistakes_exit(self):
        for template in ("{fdqn}", "{other.ip}", "x-{items}", "{ip!r}", "{ip:>9}", "{ip", 8080):
            with self.subTest(template=template), self.assertRaises(SystemExit) as cm:
                self._render({"w": template}, items=[1])
            self.assertIn("widget.a", str(cm.exception.code))

    def test_provider_with_unset_field_exits(self):
        comps = make_component({}, provides_a=[{"capability": "x.y", "value": "http://{fqdn}"}])
        with self.assertRaises(SystemExit) as cm:
            gen.build_providers(make_cfg(services={"widget": self.BLK}), comps)
        self.assertIn("x.y", str(cm.exception.code))

    def test_provides_can_reuse_own_var(self):
        comps = make_component({"w_name": "a.{domain}"}, provides_a=[
            {"capability": "x.y", "value": "https://{vars.w_name}"}])
        provs = gen.build_providers(make_cfg(services={"widget": self.BLK}), comps)
        self.assertEqual(provs["x.y"][0]["value"], "https://a.test.example.com")

    def test_vars_cannot_reference_vars(self):
        with self.assertRaises(SystemExit):
            self._render({"w": "{ip}", "x": "{vars.w}"})

    def test_var_in_both_channels_exits(self):
        comps = make_component({"w": "{ip}"}, provides_a=[{"capability": "x.y", "value": "{ip}"}])
        comps["widget"]["manifest"]["instances"]["a"]["consumes"] = {"w": {"capability": "x.y"}}
        with self.assertRaises(SystemExit) as cm:
            gen.gen_inventory(make_cfg(services={"widget": self.BLK}), "sandbox", comps)
        self.assertIn("both vars: and consumes:", str(cm.exception.code))

    def test_yaml_var_round_trips(self):
        """Whatever a value contains, YAML reads back exactly that value."""
        import yaml
        nasty = ['a"b', "a, b}", "true", "123", "1.0", "", "line\nbreak", "#c", "k: v", "*x",
                 "back\\slash", "\U0001f600", True, 7, None, "x" * 300]
        for value in nasty + [nasty, [{"n": v} for v in nasty], {"deep": {"l": nasty}}, [], {}]:
            for plain in (True, False):
                with self.subTest(value=value, plain=plain):
                    text = "\n".join(gen.yaml_var("v", value, 4, plain))
                    self.assertEqual(yaml.safe_load(text), {"v": value})

    def test_map_default_merges_key_by_key(self):
        comps = make_component({"w_repo": "{repo}"})
        icfg = comps["widget"]["manifest"]["instances"]["a"]["config"]
        icfg["defaults"]["repo"] = {"name": "r1", "url": "http://up", "tags": ["a", "b"]}
        svc = {**self.BLK, "a": {**self.BLK["a"], "repo": {"url": "http://mirror", "tags": ["c"]}}}
        ctx = gen.InstanceContext(make_cfg(services={"widget": svc}), comps["widget"], "a")
        self.assertEqual(gen.render_vars(ctx)["w_repo"],
                         {"name": "r1", "url": "http://mirror", "tags": ["c"]})
        self.assertEqual(ctx.source("repo"), "services.widget.a.repo.{url,tags} over the manifest default")
        self.assertEqual(icfg["defaults"]["repo"]["url"], "http://up")  # the manifest is not mutated

    def test_splunk_self_vars(self):
        """splunk is disabled in the golden fixture — cover its mapping here."""
        import yaml
        svc = {"enabled": True, "node": "pve", "ip": "10.10.40.17/24", "vm_id": 217,
               "cloud_init_template_id": 9002, "fqdn": "splunk.example.com", "tls": True}
        inv = yaml.safe_load(gen.gen_inventory(make_cfg(services={"splunk": svc}), "sandbox"))
        self.assertEqual(inv["all"]["children"]["splunk"]["vars"],
                         {"splunk_tls_enabled": True, "splunk_domain": "splunk.example.com"})


class TestCoreManifest(unittest.TestCase):

    def test_core_override_reaches_all_vars_and_providers(self):
        import yaml
        cfg = make_cfg()
        cfg["core"] = {"apt_repo_debian": {"remote_url": "http://mirror.example.com/debian"}}
        repo = yaml.safe_load(gen.gen_inventory(cfg, "sandbox"))["all"]["vars"]["apt_repo_debian"]
        self.assertEqual(repo["remote_url"], "http://mirror.example.com/debian")
        self.assertTrue(repo["name"])
        provided = gen.build_providers(cfg, gen.discover_components(), gen.load_core())["apt.repo"]
        self.assertIn(repo, [p["value"] for p in provided])

    def test_unknown_core_key_rejected(self):
        cfg = make_cfg()
        cfg["core"] = {"apt_repo_debain": {}}
        with self.assertRaises(SystemExit) as cm:
            gen.validate_schema(cfg)
        self.assertIn("core.apt_repo_debain (did you mean 'apt_repo_debian'?)", str(cm.exception.code))


class TestUniqueBy(unittest.TestCase):
    """many + unique_by: identical entries merge, differing ones are an error."""

    CFG = make_cfg(services={"widget": TestSelfConfigEngine.BLK})
    PROVS = [{"capability": "x.repo", "value": "{r1}"}, {"capability": "x.repo", "value": "{r2}"}]

    def _comps(self, r1, r2):
        config = {"required": ["node", "ip"], "defaults": {"r1": r1, "r2": r2}}
        comps = make_component({}, config_a=config, provides_a=self.PROVS)
        comps["widget"]["manifest"]["instances"]["b"].update(
            consumes={"b_repos": {"capability": "x.repo", "many": True, "unique_by": "name"}},
            provides=[{"capability": "x.repo", "value": "{a.r1}"}])
        return comps

    def _resolve(self, comps):
        return gen.resolve_consumes(self.CFG, comps, gen.build_providers(self.CFG, comps))

    def test_identical_merge_and_all_providers_are_named(self):
        one, two = {"name": "one", "url": "u"}, {"name": "two", "url": "u"}
        group_vars, _, sources = self._resolve(self._comps(one, two))
        self.assertEqual(group_vars["widget_b"]["b_repos"], [one, two])
        self.assertEqual(sources["widget_b"]["b_repos"], "x.repo ← widget.a, widget.b")

    def test_conflict_names_both_sources(self):
        comps = self._comps({"name": "one", "url": "u"}, {"name": "two", "url": "u"})
        inst_b = comps["widget"]["manifest"]["instances"]["b"]
        inst_b["config"]["defaults"] = {"mine": {"name": "one", "url": "other"}}
        inst_b["provides"][0]["value"] = "{mine}"
        with self.assertRaises(SystemExit) as cm:
            self._resolve(comps)
        for text in ("'one'", "widget.a", "widget.b", "other"):
            self.assertIn(text, str(cm.exception.code))

    def test_entry_without_the_key_exits(self):
        with self.assertRaises(SystemExit):
            self._resolve(self._comps({"url": "u"}, {"name": "two"}))


class TestReconvergeReport(unittest.TestCase):

    def _report(self, components, before, after):
        """Stdout of the second of two runs, given the provider set of each."""
        import contextlib, io, tempfile
        caps = sys.modules["genconfig.capabilities"]
        out, saved = io.StringIO(), caps._STATE_FILE
        with tempfile.TemporaryDirectory() as tmp:
            caps._STATE_FILE = os.path.join(tmp, "state.json")
            try:
                with contextlib.redirect_stdout(io.StringIO()):
                    gen.report_reconvergence(make_cfg(), components, before)
                with contextlib.redirect_stdout(out):
                    gen.report_reconvergence(make_cfg(), components, after)
            finally:
                caps._STATE_FILE = saved
        return out.getvalue()

    @staticmethod
    def _provs(value):
        return {"ca.url": [{"component": "p", "instance": "p", "value": value}],
                "dns.record": [{"component": "p", "instance": "p", "value": value}]}

    def test_stale_components_in_deploy_order(self):
        text = self._report(gen.discover_components(), self._provs("a"), self._provs("b"))
        names = [l.split()[1] for l in text.splitlines() if "(consumes:" in l]
        self.assertEqual(names, ["object_store", "nexus", "dns"])  # alphabetical would put dns first

    def test_map_key_order_is_not_a_change(self):
        text = self._report(gen.discover_components(),
                            self._provs({"name": "x", "url": "u"}), self._provs({"url": "u", "name": "x"}))
        self.assertEqual(text, "")


class TestUnknownKeys(unittest.TestCase):

    def _error(self, mutate):
        cfg = make_cfg()
        mutate(cfg["services"])
        with self.assertRaises(SystemExit) as cm:
            gen.validate_schema(cfg)
        return str(cm.exception.code)

    def test_typo_is_rejected_with_hint(self):
        msg = self._error(lambda s: s["object_store"].update(fdqn="x"))
        self.assertIn("services.object_store.fdqn (did you mean 'fqdn'?)", msg)

    def test_all_offenders_reported_including_disabled(self):
        def mutate(s):
            s["nexus"].update(enabled=False, bogus=1)
            s["dns"]["dist"]["client_cidr"] = []
            s["pki"]["rootca"] = {}
        msg = self._error(mutate)
        for path in ("services.nexus.bogus", "services.dns.dist.client_cidr", "services.pki.rootca"):
            self.assertIn(path, msg)

    def test_declared_keys_pass(self):
        cfg = make_cfg()
        cfg["services"]["nexus"]["resources"] = {"cores": 4}
        gen.validate_schema(cfg)

    def test_shipped_examples_use_only_declared_keys(self):
        import yaml
        for env in ("sandbox", "production"):
            with self.subTest(env=env):
                gen.validate_schema(yaml.safe_load(gen.gen_config_example(env)))


class TestProvenance(unittest.TestCase):

    def test_comment_names_env_value_or_manifest_default(self):
        cfg = make_cfg()
        out = gen.gen_inventory(cfg, "sandbox")
        self.assertIn("# services.pki.root_ca.ca_name (manifest default)", out)
        cfg["services"]["pki"]["root_ca"]["ca_name"] = "X"
        out = gen.gen_inventory(cfg, "sandbox")
        self.assertIn("step_ca_root_ca_name: X  # services.pki.root_ca.ca_name\n", out)
        self.assertIn("# ca.url ← pki.issuing_ca", out)


class TestPkiVars(unittest.TestCase):

    def test_ca_hostname_and_names(self):
        """ca.url and the CA's own DNS name come from one derivation; ca_name
        falls back to the manifest default and yields to config."""
        import yaml
        cfg = make_cfg()
        cfg["services"]["pki"]["root_ca"]["ca_name"] = "Custom Root"
        groups = yaml.safe_load(gen.gen_inventory(cfg, "sandbox"))["all"]["children"]
        self.assertEqual(groups["pki_root_ca"]["vars"], {"step_ca_root_ca_name": "Custom Root"})
        issuing = groups["pki_issuing_ca"]["vars"]
        self.assertEqual(issuing["step_ca_issuing_ca_name"], "Homelab Issuing CA")
        self.assertEqual(groups["object_store"]["vars"]["rustfs_ca_url"],
                         "https://" + issuing["step_ca_issuing_ca_dns"])

    def test_jwk_provisioner_name_has_one_source(self):
        """The CA's init var and every consumer follow the one config value."""
        import yaml
        for configured, expected in ((None, "jwk"), ("enroll", "enroll")):
            cfg = make_cfg()
            if configured:
                cfg["services"]["pki"]["issuing_ca"]["jwk_provisioner"] = configured
            groups = yaml.safe_load(gen.gen_inventory(cfg, "sandbox"))["all"]["children"]
            self.assertEqual(groups["pki_issuing_ca"]["vars"]["step_ca_issuing_jwk_provisioner"], expected)
            for name, prefix in (("object_store", "rustfs"), ("nexus", "nexus")):
                self.assertEqual(groups[name]["vars"][f"{prefix}_jwk_provisioner"], expected)


class TestStateStore(unittest.TestCase):
    """The core finds the Terraform state store by capability, not by name."""

    def test_endpoint_follows_tls(self):
        cfg = make_cfg()
        out = gen.gen_envrc(cfg, "sandbox")
        self.assertIn('export S3_ENDPOINT="http://10.10.40.5:9000"', out)
        self.assertNotIn("AWS_CA_BUNDLE", out)
        cfg["services"]["object_store"]["tls"] = True
        out = gen.gen_envrc(cfg, "sandbox")
        self.assertIn('export S3_ENDPOINT="https://object-store.example.com:9000"', out)
        self.assertIn("export AWS_CA_BUNDLE=", out)

    def test_facts_merge_resource_overrides(self):
        cfg = make_cfg()
        cfg["services"]["object_store"]["resources"] = {"disk_gb": 20}
        out = gen.shell_facts(cfg, gen.discover_components())
        self.assertIn("STORE_COMPONENT=object_store\n", out)
        self.assertIn("STORE_DISK_GB=20\n", out)
        self.assertIn("STORE_MEMORY_MB=2048\n", out)

    def test_no_store_configured(self):
        cfg = make_cfg()
        del cfg["services"]["object_store"]
        self.assertNotIn("S3_ENDPOINT", gen.gen_envrc(cfg, "sandbox"))
        self.assertIn("STATE_STORE := \n", gen.gen_env_mk(cfg, "sandbox"))
        with self.assertRaises(SystemExit):
            gen.shell_facts(cfg, gen.discover_components())


class TestRetiredGroupVars(unittest.TestCase):

    def test_only_generated_files_removed(self):
        import contextlib, tempfile
        with tempfile.TemporaryDirectory() as d:
            for rel, text in (("g/vars.yml", "# Generated by scripts/generate-configs.py from x\na: 1\n"),
                              ("all/mine.yml", "---\na: 1\n")):
                os.makedirs(os.path.dirname(os.path.join(d, rel)))
                with open(os.path.join(d, rel), "w") as f:
                    f.write(text)
            with contextlib.redirect_stdout(io.StringIO()):
                gen.remove_retired_group_vars(d)
            self.assertEqual(sorted(os.listdir(d)), ["all"])
            self.assertTrue(os.path.exists(os.path.join(d, "all", "mine.yml")))


# ---------------------------------------------------------------------------
# .envrc smart-merge tests (atomic_write)
# ---------------------------------------------------------------------------

class TestEnvrcSmartMerge(unittest.TestCase):

    def _merge(self, existing, generated):
        """Run atomic_write against a real temp .envrc and return the merged text."""
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, ".envrc")
            with open(path, "w") as f:
                f.write(existing)
            return gen.atomic_write(path, generated)

    def test_generator_conditional_line_not_carried(self):
        """Turning TLS off drops the generated CA bundle line; operator keys stay."""
        existing = ('export AWS_CA_BUNDLE="${_envrc_dir}/.pki/root_ca.crt"\n'
                    'export MY_KEY="mine"\n')
        merged = self._merge(existing, "# nothing conditional emitted\n")
        self.assertNotIn("AWS_CA_BUNDLE", merged)
        self.assertIn('export MY_KEY="mine"', merged)

    def test_filled_secret_preserved(self):
        """A filled-in secret survives regeneration over its CHANGE_ME slot."""
        existing  = 'export S3_ROOT_PASSWORD="realvalue123"\n'
        generated = f'export S3_ROOT_PASSWORD="{gen.CHANGE_ME}"\n'
        merged = self._merge(existing, generated)
        self.assertIn('export S3_ROOT_PASSWORD="realvalue123"', merged)
        self.assertNotIn(gen.CHANGE_ME, merged)

    def test_operator_added_key_carried_over(self):
        """An export the generator never emitted is carried, not deleted."""
        existing = (
            'export S3_ROOT_PASSWORD="realvalue123"\n'
            'export OPERATOR_CUSTOM_FLAG="keep-me"\n'
        )
        generated = f'export S3_ROOT_PASSWORD="{gen.CHANGE_ME}"\n'
        merged = self._merge(existing, generated)
        self.assertIn('export OPERATOR_CUSTOM_FLAG="keep-me"', merged)
        self.assertIn(".envrc.local", merged)  # carried block points at the seam

    def test_carry_over_idempotent(self):
        """Regenerating twice does not duplicate carried lines or headers."""
        existing  = 'export OPERATOR_CUSTOM_FLAG="keep-me"\n'
        generated = f'export S3_ROOT_PASSWORD="{gen.CHANGE_ME}"\n'
        once  = self._merge(existing, generated)
        twice = self._merge(once, generated)
        self.assertEqual(once.count('export OPERATOR_CUSTOM_FLAG="keep-me"'), 1)
        self.assertEqual(twice.count('export OPERATOR_CUSTOM_FLAG="keep-me"'), 1)
        self.assertEqual(
            twice.count("Preserved from the previous .envrc"), 1,
            "carry-over header must not accumulate across regenerations",
        )

    def test_emitted_commented_var_not_carried(self):
        """A var the template emits commented-out (opt-in) is not duplicated by carry-over."""
        existing  = 'export SSL_CERT_FILE=/workspace/.pki/root_ca.crt\n'
        generated = '# export SSL_CERT_FILE=/workspace/.pki/root_ca.crt\n'
        merged = self._merge(existing, generated)
        # uncommented-opt-in restore path handles it; carry-over must not add a second copy
        self.assertEqual(merged.count("export SSL_CERT_FILE"), 1)


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    unittest.main(verbosity=2 if "-v" in sys.argv else 1)
