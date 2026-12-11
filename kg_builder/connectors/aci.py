"""Cisco ACI connector — fabric + policy graph via the APIC REST API.

Rank 10 in the connector map (``docs/connectors.md``): contracts,
EPGs and endpoints are a firewall-like policy graph for data-centre
fabrics, and APIC REST exposes the whole object model. This is the
layer where "checkout is slow" becomes "the web EPG can no longer
reach the db EPG" — exactly the context a troubleshooting agent
needs below the service boundary.

Needs ``APIC_URL`` (e.g. https://apic.example.com),
``APIC_USERNAME`` and ``APIC_PASSWORD``. Auth is the APIC token
flow: POST ``/api/aaaLogin.json``, then the returned token rides
as the ``APIC-cookie`` cookie on every GET; a best-effort
``aaaLogout`` runs at the end so the session is not left open.
Optional: ``APIC_VERIFY_TLS=false`` for an APIC with a self-signed
certificate (verification is on by default, like DNA Center, F5
and Infoblox). Use a read-only user (the ``read-all`` role or a
custom role with read access to the tenants you care about) — this
connector only ever GETs after login.

What it pulls (class queries, paged):
- ``fabricNode`` (+ health) -> Switch / NetworkDevice nodes:
  spines as CoreSwitch, leaves as AccessSwitch, APIC controllers
  as NetworkDevice, with model/serial/firmware
- ``fvTenant`` -> LogicalNetwork, ``fvAp`` -> BusinessApplication,
  ``fvAEPg`` -> SecurityZone (an EPG is a group of endpoints under
  one policy — a security zone in the ontology's terms)
- ``fvCtx`` -> VRF, ``fvBD`` -> LogicalNetwork (bridge domain),
  wired EPG -> BD -> VRF so an endpoint's L2/L3 context is in the
  graph, not just its policy group
- ``vzBrCP`` -> FirewallPolicy (a contract), with
  ``fvRsConsumer`` / ``fvRsProvider`` turned into the edge that
  matters: consumer EPG DEPENDS_ON provider EPG, and the contract
  policy APPLIES_TO both
- ``fvCEp`` -> Server + Interface + IPAddress, MEMBER_OF its EPG;
  when APIC reports the path attachment (``fvRsCEpToPathEp``) the
  endpoint interface CONNECTS_TO the leaf port it was learned on

No new ontology class was needed: tenant/AP/EPG/contract map onto
LogicalNetwork / BusinessApplication / SecurityZone /
FirewallPolicy, which already carry them.

Status is mapped honestly from APIC's own fields, never invented:
a fabric node is ``down`` when ``fabricSt`` is out-of-service or
``adSt`` is off; otherwise its health score decides — 100 is
``up``, 1-99 is ``degraded`` (faults are present), 0 is ``down``.
In-service with no health reported is ``up``; anything else
carries no status. Tenant/EPG health scores land in descriptions
(SecurityZone carries no status in the ontology). Endpoints carry
no status: ``fvCEp`` reports how an endpoint was learned, not
whether it is alive, and learned is not the same as up.

Reconcile-first, like the other connectors: ``discoverySource``
"Cisco APIC REST", ``confidence`` 0.95 (the controller reporting
its own fabric and policy state), ``lastSeen`` on every node.

Honest limits: no live APIC was available, so this is
fake-transport tested against the APIC REST documentation shapes
(class queries, ``imdata`` envelopes, DN formats, health children
via ``rsp-subtree-include=health``). Faults/events
(``faultInst``) are not pulled — health scores are the summary,
not the fault list. Contract subjects/filters (``vzSubj`` /
``vzFilter``) are not carried, so a contract says *that* two EPGs
may talk, not on which ports. L3Outs, external EPGs, service
graphs, VMM integration and multi-pod/multi-site (MSO/NDO) are
not modelled. Endpoint IPs come from ``fvCEp.ip`` and ``fvIp``
children when present; an endpoint learned by MAC only gets no
IPAddress node rather than an invented one.
"""

from __future__ import annotations

import ipaddress
import re
from datetime import datetime, timezone
from urllib.parse import urlencode

import requests

from ..config import Config
from ..model import Topology
from .base import Connector, ConnectorError, require_env

SOURCE = "Cisco APIC REST"
PAGE_SIZE = 1000

_TENANT_RE = re.compile(r"^uni/tn-([^/]+)")
_AP_RE = re.compile(r"^uni/tn-([^/]+)/ap-([^/]+)")
_EPG_RE = re.compile(r"^uni/tn-([^/]+)/ap-([^/]+)/epg-([^/]+)")
_NODE_RE = re.compile(r"topology/pod-(\d+)/node-(\d+)")
_PATH_RE = re.compile(r"paths-(\d+)/pathep-\[(.+)\]$")


def _attrs(obj: dict) -> dict:
    """The single class dict in an imdata element -> its attributes."""
    for value in obj.values():
        if isinstance(value, dict):
            return value.get("attributes") or {}
    return {}


def _children(obj: dict, cls: str) -> list[dict]:
    """Child objects of one class from an imdata element."""
    out = []
    for value in obj.values():
        if isinstance(value, dict):
            for child in value.get("children") or []:
                if isinstance(child, dict) and cls in child:
                    out.append(child[cls].get("attributes") or {})
    return out


def _health(obj: dict) -> int | None:
    """Health score (0-100) from a healthInst child, or None."""
    for attrs in _children(obj, "healthInst"):
        try:
            return int(attrs.get("cur"))
        except (TypeError, ValueError):
            continue
    return None


def _node_status(attrs: dict, health: int | None) -> str | None:
    """Fabric node status from fabricSt/adSt + health (see docstring)."""
    if (attrs.get("fabricSt") or "").lower() == "out-of-service":
        return "down"
    if (attrs.get("adSt") or "").lower() == "off":
        return "down"
    if health is not None:
        if health >= 100:
            return "up"
        if health > 0:
            return "degraded"
        return "down"
    if (attrs.get("fabricSt") or "").lower() == "in-service":
        return "up"
    return None


def _tenant_of(dn: str) -> str:
    match = _TENANT_RE.match(dn or "")
    return match.group(1) if match else ""


class ACIConnector(Connector):
    name = "aci"

    def __init__(self, session=None):
        # session is injectable so tests can pass a fake transport.
        self._session = session

    def discover(self, config: Config) -> Topology:
        base = require_env(config.apic_url, "APIC_URL", "aci").rstrip("/")
        user = require_env(config.apic_username, "APIC_USERNAME", "aci")
        password = require_env(
            config.apic_password, "APIC_PASSWORD", "aci")
        verify = config.apic_verify_tls
        session = self._session or requests.Session()
        token = self._login(session, base, user, password, verify)
        try:
            return self._discover(session, base, token, verify)
        finally:
            self._logout(session, base, token, user, verify)

    def _discover(self, session, base, token, verify) -> Topology:
        seen = datetime.now(timezone.utc).isoformat()
        t = Topology()
        emitted: set[str] = set()

        def node(label, node_id, labels=None, **props):
            if node_id in emitted:
                return
            emitted.add(node_id)
            t.add_node(label, node_id, labels=labels,
                       discoverySource=SOURCE, confidence=0.95,
                       lastSeen=seen, **props)

        def ensure_tenant(name: str) -> str:
            tenant_id = f"tenant:{name}"
            node("LogicalNetwork", tenant_id, name=name,
                 description=f"ACI tenant {name}")
            return tenant_id

        def ensure_app(tenant: str, app: str) -> str:
            app_id = f"app:{tenant}/{app}"
            if app_id not in emitted:
                node("BusinessApplication", app_id, name=app,
                     description=f"ACI application profile {app} "
                                 f"in tenant {tenant}")
                t.add_rel("PART_OF", app_id, ensure_tenant(tenant))
            return app_id

        def ensure_epg(tenant: str, app: str, epg: str) -> str:
            epg_id = f"zone:{tenant}/{app}/{epg}"
            if epg_id not in emitted:
                node("SecurityZone", epg_id, name=epg,
                     description=f"ACI EPG {epg} in {tenant}/{app}")
                t.add_rel("PART_OF", epg_id, ensure_app(tenant, app))
            return epg_id

        # --- Fabric nodes -------------------------------------------
        device_by_node: dict[str, str] = {}
        for obj in self._class(session, base, token, "fabricNode",
                               verify, health=True):
            attrs = _attrs(obj)
            dn = attrs.get("dn") or ""
            match = _NODE_RE.search(dn)
            name = attrs.get("name") or (
                f"node-{match.group(2)}" if match else "")
            if not name:
                continue
            role = (attrs.get("role") or "").lower()
            if role == "spine":
                label, labels = "CoreSwitch", ["Switch", "NetworkDevice"]
            elif role == "leaf":
                label, labels = "AccessSwitch", ["Switch", "NetworkDevice"]
            else:  # controller or unknown: a device, nothing more
                label, labels = "NetworkDevice", []
            device_id = f"device:{name}"
            bits = [f"ACI {role or 'fabric node'}"]
            if match:
                bits.append(f"pod {match.group(1)} node {match.group(2)}")
            if attrs.get("address"):
                bits.append(f"TEP {attrs['address']}")
            health = _health(obj)
            if health is not None:
                bits.append(f"health {health}/100")
            props = {"hostname": name, "vendorName": "Cisco",
                     "description": "; ".join(bits)}
            if attrs.get("model"):
                props["model"] = attrs["model"]
            if attrs.get("serial"):
                props["serialNumber"] = attrs["serial"]
            if attrs.get("version"):
                props["firmwareVersion"] = attrs["version"]
            status = _node_status(attrs, health)
            if status:
                props["status"] = status
            node(label, device_id, labels=labels, **props)
            node_key = str(attrs.get("id") or
                           (match.group(2) if match else ""))
            if node_key:
                device_by_node[node_key] = device_id

        # --- Tenants / application profiles / EPGs ------------------
        for obj in self._class(session, base, token, "fvTenant",
                               verify, health=True):
            attrs = _attrs(obj)
            name = attrs.get("name") or _tenant_of(attrs.get("dn") or "")
            if not name:
                continue
            bits = [f"ACI tenant {name}"]
            if attrs.get("descr"):
                bits.append(str(attrs["descr"]))
            health = _health(obj)
            if health is not None:
                bits.append(f"health {health}/100")
            node("LogicalNetwork", f"tenant:{name}", name=name,
                 description="; ".join(bits))

        for obj in self._class(session, base, token, "fvAp", verify):
            attrs = _attrs(obj)
            match = _AP_RE.match(attrs.get("dn") or "")
            if not match:
                continue
            tenant, app = match.group(1), attrs.get("name") or match.group(2)
            app_id = f"app:{tenant}/{app}"
            bits = [f"ACI application profile {app} in tenant {tenant}"]
            if attrs.get("descr"):
                bits.append(str(attrs["descr"]))
            node("BusinessApplication", app_id, name=app,
                 description="; ".join(bits))
            t.add_rel("PART_OF", app_id, ensure_tenant(tenant))

        for obj in self._class(session, base, token, "fvAEPg",
                               verify, health=True):
            attrs = _attrs(obj)
            match = _EPG_RE.match(attrs.get("dn") or "")
            if not match:
                continue
            tenant, app = match.group(1), match.group(2)
            epg = attrs.get("name") or match.group(3)
            epg_id = f"zone:{tenant}/{app}/{epg}"
            bits = [f"ACI EPG {epg} in {tenant}/{app}"]
            if attrs.get("descr"):
                bits.append(str(attrs["descr"]))
            if attrs.get("pcEnfPref"):
                bits.append(f"policy enforcement "
                            f"{attrs['pcEnfPref']}")
            health = _health(obj)
            if health is not None:
                bits.append(f"health {health}/100")
            node("SecurityZone", epg_id, name=epg,
                 description="; ".join(bits))
            t.add_rel("PART_OF", epg_id, ensure_app(tenant, app))

        # --- VRFs and bridge domains --------------------------------
        for obj in self._class(session, base, token, "fvCtx", verify):
            attrs = _attrs(obj)
            tenant = _tenant_of(attrs.get("dn") or "")
            name = attrs.get("name") or ""
            if not tenant or not name:
                continue
            vrf_id = f"vrf:{tenant}/{name}"
            bits = [f"ACI VRF {name} in tenant {tenant}"]
            if attrs.get("descr"):
                bits.append(str(attrs["descr"]))
            node("VRF", vrf_id, name=name, description="; ".join(bits))
            t.add_rel("PART_OF", vrf_id, ensure_tenant(tenant))

        for obj in self._class(session, base, token, "fvBD", verify):
            attrs = _attrs(obj)
            tenant = _tenant_of(attrs.get("dn") or "")
            name = attrs.get("name") or ""
            if not tenant or not name:
                continue
            bd_id = f"bd:{tenant}/{name}"
            bits = [f"ACI bridge domain {name} in tenant {tenant}"]
            if attrs.get("descr"):
                bits.append(str(attrs["descr"]))
            if attrs.get("unicastRoute"):
                bits.append(f"unicast routing {attrs['unicastRoute']}")
            node("LogicalNetwork", bd_id, name=name,
                 description="; ".join(bits))
            t.add_rel("PART_OF", bd_id, ensure_tenant(tenant))

        # BD -> VRF, EPG -> BD: the L2/L3 context under the policy.
        for obj in self._class(session, base, token, "fvRsCtx",
                               verify, tolerant=True):
            attrs = _attrs(obj)
            dn = attrs.get("dn") or ""
            tenant = _tenant_of(dn)
            bd_match = re.search(r"/BD-([^/]+)/", dn)
            ctx = attrs.get("tnFvCtxName") or ""
            if tenant and bd_match and ctx:
                t.add_rel("MEMBER_OF", f"bd:{tenant}/{bd_match.group(1)}",
                          f"vrf:{tenant}/{ctx}")
        for obj in self._class(session, base, token, "fvRsBd",
                               verify, tolerant=True):
            attrs = _attrs(obj)
            match = _EPG_RE.match(attrs.get("dn") or "")
            bd = attrs.get("tnFvBDName") or ""
            if match and bd:
                epg_id = ensure_epg(match.group(1), match.group(2),
                                    match.group(3))
                t.add_rel("DEPENDS_ON", epg_id,
                          f"bd:{match.group(1)}/{bd}")

        # --- Contracts: consumer EPG depends on provider EPG --------
        contract_ids: dict[str, str] = {}

        def ensure_contract(tenant: str, name: str) -> str:
            contract_id = f"policy:{tenant}/{name}"
            if contract_id not in emitted:
                node("FirewallPolicy", contract_id, name=name,
                     description=f"ACI contract {name} in tenant "
                                 f"{tenant} (referenced by an EPG; "
                                 "not returned by the contract list)")
                t.add_rel("PART_OF", contract_id, ensure_tenant(tenant))
            contract_ids[f"uni/tn-{tenant}/brc-{name}"] = contract_id
            return contract_id

        for obj in self._class(session, base, token, "vzBrCP", verify):
            attrs = _attrs(obj)
            tenant = _tenant_of(attrs.get("dn") or "")
            name = attrs.get("name") or ""
            if not tenant or not name:
                continue
            contract_id = f"policy:{tenant}/{name}"
            bits = [f"ACI contract {name} in tenant {tenant}"]
            if attrs.get("descr"):
                bits.append(str(attrs["descr"]))
            if attrs.get("scope"):
                bits.append(f"scope {attrs['scope']}")
            node("FirewallPolicy", contract_id, name=name,
                 description="; ".join(bits))
            t.add_rel("PART_OF", contract_id, ensure_tenant(tenant))
            contract_ids[attrs.get("dn") or
                         f"uni/tn-{tenant}/brc-{name}"] = contract_id

        def contract_refs(cls: str) -> dict[str, list[str]]:
            """contract DN -> EPG ids consuming/providing it."""
            refs: dict[str, list[str]] = {}
            for obj in self._class(session, base, token, cls,
                                   verify, tolerant=True):
                attrs = _attrs(obj)
                match = _EPG_RE.match(attrs.get("dn") or "")
                if not match:
                    continue
                tenant = match.group(1)
                contract_dn = attrs.get("tDn") or ""
                if not contract_dn and attrs.get("tnVzBrCPName"):
                    contract_dn = (f"uni/tn-{tenant}/brc-"
                                   f"{attrs['tnVzBrCPName']}")
                if not contract_dn:
                    continue
                epg_id = ensure_epg(tenant, match.group(2),
                                    match.group(3))
                refs.setdefault(contract_dn, []).append(epg_id)
            return refs

        consumers = contract_refs("fvRsConsumer")
        providers = contract_refs("fvRsProvider")
        for contract_dn in sorted(set(consumers) | set(providers)):
            tenant = _tenant_of(contract_dn)
            name = contract_dn.rsplit("/brc-", 1)[-1]
            contract_id = contract_ids.get(contract_dn) or \
                ensure_contract(tenant, name)
            for epg_id in consumers.get(contract_dn, []):
                t.add_rel("APPLIES_TO", contract_id, epg_id)
                for provider_id in providers.get(contract_dn, []):
                    if provider_id != epg_id:
                        t.add_rel("DEPENDS_ON", epg_id, provider_id)
            for epg_id in providers.get(contract_dn, []):
                t.add_rel("APPLIES_TO", contract_id, epg_id)

        # --- Endpoints ----------------------------------------------
        seen_ips: set[str] = set()
        for obj in self._class(session, base, token, "fvCEp", verify,
                               subtree_children=True):
            attrs = _attrs(obj)
            match = _EPG_RE.match(attrs.get("dn") or "")
            mac = (attrs.get("mac") or "").lower()
            if not match or not mac:
                continue
            tenant, app, epg = match.groups()
            epg_id = ensure_epg(tenant, app, epg)
            server_id = f"server:{tenant}/{app}/{epg}/{mac}"
            bits = [f"ACI endpoint {mac} in {tenant}/{app}/{epg}"]
            if attrs.get("encap"):
                bits.append(f"encap {attrs['encap']}")
            if attrs.get("lcC"):
                bits.append(f"learned via {attrs['lcC']}")
            props = {"name": attrs.get("name") or mac,
                     "description": "; ".join(bits)}
            node("Server", server_id, **props)
            t.add_rel("MEMBER_OF", server_id, epg_id)
            iface_id = f"interface:{tenant}/{app}/{epg}/{mac}:aci"
            node("Interface", iface_id, name=mac,
                 description=f"endpoint interface for {mac}")
            t.add_rel("HAS_INTERFACE", server_id, iface_id)

            addresses = []
            if attrs.get("ip"):
                addresses.append(str(attrs["ip"]))
            for child in _children(obj, "fvIp"):
                if child.get("addr"):
                    addresses.append(str(child["addr"]))
            for address in addresses:
                bare = address.split("/", 1)[0]
                try:
                    ip = ipaddress.ip_address(bare)
                except ValueError:
                    continue
                if ip.is_unspecified:
                    continue  # MAC-only endpoint: no invented IP
                if bare not in seen_ips:
                    seen_ips.add(bare)
                    node("IPAddress", f"ip:{bare}", ipAddressValue=bare)
                t.add_rel("HAS_IP_ADDRESS", iface_id, f"ip:{bare}")

            for child in _children(obj, "fvRsCEpToPathEp"):
                path = _PATH_RE.search(child.get("tDn") or "")
                if not path:
                    continue
                device_id = device_by_node.get(path.group(1))
                if not device_id:
                    continue  # leaf not in the fabric list: no stub
                port = path.group(2)
                leaf_iface = (f"interface:"
                              f"{device_id.split(':', 1)[1]}:{port}")
                node("Interface", leaf_iface, name=port,
                     description=f"ACI leaf port {port}")
                t.add_rel("HAS_INTERFACE", device_id, leaf_iface)
                t.add_rel("CONNECTS_TO", iface_id, leaf_iface)
                t.add_rel("CONNECTS_TO", leaf_iface, iface_id)

        return t

    # --- APIC REST plumbing ------------------------------------------

    def _login(self, session, base, user, password, verify) -> str:
        resp = session.post(
            f"{base}/api/aaaLogin.json",
            json={"aaaUser": {"attributes": {"name": user,
                                             "pwd": password}}},
            timeout=30, verify=verify)
        if resp.status_code in (401, 403):
            raise ConnectorError(
                "APIC credentials rejected "
                f"({resp.status_code}) — check APIC_USERNAME / "
                "APIC_PASSWORD")
        resp.raise_for_status()
        token = ""
        for obj in (resp.json() or {}).get("imdata") or []:
            token = _attrs(obj).get("token") or token
        if not token:
            raise ConnectorError(
                "APIC login returned no token — check APIC_USERNAME / "
                "APIC_PASSWORD and the user's role")
        return token

    def _logout(self, session, base, token, user, verify) -> None:
        # Best effort: a failed logout must not fail discovery.
        try:
            session.post(
                f"{base}/api/aaaLogout.json",
                json={"aaaUser": {"attributes": {"name": user}}},
                headers={"Cookie": f"APIC-cookie={token}"},
                timeout=30, verify=verify)
        except Exception:  # noqa: BLE001, S110 - best-effort logout
            pass

    def _class(self, session, base, token, cls, verify,
               health=False, subtree_children=False,
               tolerant=False) -> list[dict]:
        """All objects of one APIC class, paged."""
        objects: list[dict] = []
        page = 0
        while True:
            params = {"page-size": PAGE_SIZE, "page": page}
            if health:
                params["rsp-subtree-include"] = "health"
            if subtree_children:
                params["rsp-subtree"] = "children"
            url = f"{base}/api/class/{cls}.json?{urlencode(params)}"
            resp = session.get(
                url, headers={"Cookie": f"APIC-cookie={token}"},
                timeout=30, verify=verify)
            if resp.status_code in (401, 403):
                raise ConnectorError(
                    f"APIC token rejected ({resp.status_code}) on "
                    f"{cls} — the user's role may not read it")
            if tolerant and resp.status_code >= 400:
                # Relation classes vary by APIC version; a missing
                # one means no edges of that kind, not a failure.
                return objects
            resp.raise_for_status()
            data = resp.json() or {}
            imdata = [o for o in data.get("imdata") or []
                      if isinstance(o, dict)]
            objects.extend(imdata)
            try:
                total = int(data.get("totalCount"))
            except (TypeError, ValueError):
                total = len(objects)
            if not imdata or len(objects) >= total:
                return objects
            page += 1
