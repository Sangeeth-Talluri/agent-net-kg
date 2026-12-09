"""NetBox connector — the #1 discovery source for agent-net-kg.

Needs ``NETBOX_URL`` (e.g. https://netbox.example.com) and
``NETBOX_TOKEN`` (a read-only API token). Optional ``NETBOX_SITE``
limits discovery to one site slug.

What it pulls (read-only — it never writes to NetBox):
- sites -> Site nodes
- devices -> NetworkDevice nodes (label by role: router, switch,
  firewall, ...), locatedAt their site
- circuits -> Link nodes, with circuit terminations wiring
  site USES_CIRCUIT link and link TERMINATES_AT device
- prefixes -> IPPrefix nodes, locatedAt their site when set

Reconcile-first: every node carries ``discoverySource`` ("NetBox API"),
``confidence`` 0.9 (NetBox is the intended state, authored by humans),
and ``lastSeen``. The graph can therefore show drift between what
NetBox says should exist and what live connectors (Meraki, SNMP LLDP,
AWS) actually see — that drift is the interesting signal.
"""

from __future__ import annotations

from datetime import datetime, timezone

import requests

from ..config import Config
from ..model import Topology
from .base import Connector, ConnectorError, require_env

_ROLE_TO_LABEL = {
    "router": "Router",
    "core-router": "Router",
    "edge-router": "Router",
    "switch": "Switch",
    "core-switch": "Switch",
    "access-switch": "Switch",
    "firewall": "Firewall",
    "load-balancer": "LoadBalancer",
    "access-point": "AccessPoint",
    "wireless-controller": "WirelessController",
    "sd-wan": "SDWANEdge",
    "sdwan": "SDWANEdge",
}

_DEVICE_STATUS = {"active": "up", "offline": "down", "failed": "down"}
_CIRCUIT_STATUS = {
    "active": "up",
    "offline": "down",
    "decommissioned": "down",
    "deprovisioning": "down",
}


def _device_label(role_slug: str) -> str:
    return _ROLE_TO_LABEL.get((role_slug or "").lower(), "NetworkDevice")


def _status(mapping: dict, raw: str, default: str) -> str:
    return mapping.get((raw or "").lower(), default)


def _slug(name: str) -> str:
    return "".join(ch if ch.isalnum() else "-" for ch in name.lower()).strip("-")


class NetBoxConnector(Connector):
    name = "netbox"

    def __init__(self, session=None):
        # session is injectable so tests can pass a fake transport.
        self._session = session

    def discover(self, config: Config) -> Topology:
        base = require_env(config.netbox_url, "NETBOX_URL", "netbox").rstrip("/")
        token = require_env(config.netbox_token, "NETBOX_TOKEN", "netbox")
        session = self._session or requests.Session()
        if self._session is None:
            session.headers.update({"Authorization": f"Token {token}",
                                    "Accept": "application/json"})
        seen = datetime.now(timezone.utc).isoformat()
        t = Topology()

        def node(label, node_id, **props):
            t.add_node(label, node_id, discoverySource="NetBox API",
                       confidence=0.9, lastSeen=seen, **props)

        sites = self._get_all(session, f"{base}/api/dcim/sites/")
        for site in sites:
            slug = site.get("slug") or str(site["id"])
            node("Site", f"site:{slug}", name=site.get("name", slug))

        devices = self._get_all(session, f"{base}/api/dcim/devices/",
                                params={"site": config.netbox_site}
                                if config.netbox_site else None)
        for dev in devices:
            name = dev.get("name") or f"netbox-{dev['id']}"
            role = (dev.get("role") or {}).get("slug", "")
            props = {
                "hostname": name,
                "status": _status(_DEVICE_STATUS, dev.get("status", {}).get("value", ""), "up"),
                "netboxStatus": dev.get("status", {}).get("value", ""),
            }
            if dev.get("serial"):
                props["serialNumber"] = dev["serial"]
            if (dev.get("device_type") or {}).get("model"):
                props["model"] = dev["device_type"]["model"]
            node(_device_label(role), f"device:{name}", **props)
            site = dev.get("site") or {}
            if site.get("slug"):
                t.add_rel("LOCATED_AT", f"device:{name}", f"site:{site['slug']}")

        circuits = self._get_all(session, f"{base}/api/circuits/circuits/")
        seen_carriers: set[str] = set()
        for c in circuits:
            cid = c.get("cid") or f"netbox-{c['id']}"
            props = {
                "circuitId": cid,
                "status": _status(_CIRCUIT_STATUS, c.get("status", {}).get("value", ""), "degraded"),
            }
            if c.get("commit_rate"):
                props["bandwidthMbps"] = int(c["commit_rate"]) // 1000
            node("Link", f"link:{cid}", **props)
            provider = (c.get("provider") or {}).get("name", "")
            if provider and _slug(provider) not in seen_carriers:
                seen_carriers.add(_slug(provider))
                node("Carrier", f"carrier:{_slug(provider)}",
                     name=provider)

        terminations = self._get_all(
            session, f"{base}/api/circuits/circuit-terminations/")
        circuit_by_id = {c["id"]: (c.get("cid") or f"netbox-{c['id']}")
                         for c in circuits}
        provider_by_id = {c["id"]: (c.get("provider") or {}).get("name", "")
                          for c in circuits}
        for term in terminations:
            circuit = term.get("circuit") or {}
            cid = circuit_by_id.get(circuit.get("id"))
            if not cid:
                continue
            link_id = f"link:{cid}"
            term_type = term.get("termination_type", "")
            obj = term.get("termination") or {}
            if term_type == "dcim.site" and obj.get("slug"):
                site_id = f"site:{obj['slug']}"
                if config.netbox_site and obj["slug"] != config.netbox_site:
                    continue
                t.add_rel("USES_CIRCUIT", site_id, link_id)
                provider = provider_by_id.get(circuit.get("id"), "")
                if provider:
                    t.add_rel("PROVIDES_CONNECTIVITY_TO",
                              f"carrier:{_slug(provider)}", site_id)
            elif term_type == "dcim.device" and obj.get("name"):
                t.add_rel("TERMINATES_AT", link_id, f"device:{obj['name']}")

        prefixes = self._get_all(session, f"{base}/api/ipam/prefixes/")
        for p in prefixes:
            prefix = p.get("prefix", "")
            if not prefix:
                continue
            node("IPPrefix", f"prefix:{prefix}", cidr=prefix)
            site = p.get("site") or {}
            if site.get("slug"):
                t.add_rel("LOCATED_AT", f"prefix:{prefix}", f"site:{site['slug']}")

        return t

    def _get_all(self, session, url, params=None):
        """GET a list endpoint, following NetBox pagination."""
        items, next_url, next_params = [], url, params
        while next_url:
            resp = session.get(next_url, params=next_params, timeout=30)
            if resp.status_code == 401:
                raise ConnectorError("NetBox token rejected (401)")
            resp.raise_for_status()
            data = resp.json()
            items.extend(data.get("results", []))
            next_url = data.get("next")
            next_params = None  # `next` already carries the query string
        return items
