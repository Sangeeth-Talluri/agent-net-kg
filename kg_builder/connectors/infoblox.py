"""Infoblox connector — authoritative IPAM/DNS from NIOS WAPI.

Rank 8 in the connector map (``docs/connectors.md``): in enterprises
that run Infoblox, it is the authoritative IP/prefix/DNS/DHCP source —
the one IPAM whose data NetBox cannot already supply.

Needs ``INFOBLOX_URL`` (e.g. https://gridmaster.example.com),
``INFOBLOX_USERNAME`` and ``INFOBLOX_PASSWORD`` (a read-only WAPI
user). Optional: ``INFOBLOX_WAPI_VERSION`` (default ``2.12``),
``INFOBLOX_NETWORK_VIEW`` (limit to one network view), and
``INFOBLOX_VERIFY_TLS=false`` for a Grid Master with a self-signed
certificate (verification is on by default, like DNA Center).

What it pulls (read-only GETs — it never writes to the grid):
- ``network`` -> IPPrefix nodes, id ``prefix:<cidr>`` — the same id
  the NetBox connector mints, so the two IPAMs merge on one node and
  disagreement between them is visible as drift
- ``ipv4address`` with status USED -> IPAddress nodes, id
  ``ip:<addr>`` (same convention as the firewall/Zabbix connectors),
  PART_OF their network's prefix; DNS names, MAC, lease state and
  conflict flag ride along as properties. UNUSED addresses are
  skipped: an enterprise grid holds millions of them and they carry
  no topology signal.
- ``record:host`` -> Server nodes (hostname = the DNS name) with one
  Interface per host record linking its IPv4/IPv6 addresses via
  HAS_IP_ADDRESS, so a service's endpoint host resolves to the same
  IPAddress nodes the address list produced.

Reconcile-first, like NetBox: ``discoverySource`` "Infoblox WAPI",
``confidence`` 0.9 (authoritative IPAM, but authored intent, not live
observation), ``lastSeen`` on every node.

Honest limits: no live Grid Master was available, so this is
fake-transport tested against the WAPI documentation shapes.
IPv6 networks/addresses (``ipv6network``/``ipv6address``) are not
pulled yet — host records' IPv6 addresses are. DHCP ranges and
leases are not separate nodes; lease state arrives on the address.
"""

from __future__ import annotations

from datetime import datetime, timezone

import requests

from ..config import Config
from ..model import Topology
from .base import Connector, ConnectorError, require_env

SOURCE = "Infoblox WAPI"
_PAGE_SIZE = 1000


class InfobloxConnector(Connector):
    name = "infoblox"

    def __init__(self, session=None):
        # session is injectable so tests can pass a fake transport.
        self._session = session

    def discover(self, config: Config) -> Topology:
        base = require_env(config.infoblox_url, "INFOBLOX_URL",
                           "infoblox").rstrip("/")
        user = require_env(config.infoblox_username,
                           "INFOBLOX_USERNAME", "infoblox")
        password = require_env(config.infoblox_password,
                               "INFOBLOX_PASSWORD", "infoblox")
        version = config.infoblox_wapi_version or "2.12"
        session = self._session or requests.Session()
        if self._session is None:
            session.auth = (user, password)
            session.headers.update({"Accept": "application/json"})
        seen = datetime.now(timezone.utc).isoformat()
        t = Topology()

        def node(label, node_id, **props):
            t.add_node(label, node_id, discoverySource=SOURCE,
                       confidence=0.9, lastSeen=seen, **props)

        view = config.infoblox_network_view
        view_filter = {"network_view": view} if view else {}

        # --- Networks -> IPPrefix ------------------------------------
        networks = self._get_all(
            session, base, version, "network",
            "network,network_view,comment", view_filter,
            config.infoblox_verify_tls)
        known_prefixes = set()
        for net in networks:
            cidr = net.get("network", "")
            if not cidr:
                continue
            known_prefixes.add(cidr)
            props = {"cidr": cidr}
            if net.get("network_view"):
                props["networkView"] = net["network_view"]
            if net.get("comment"):
                props["description"] = net["comment"]
            node("IPPrefix", f"prefix:{cidr}", **props)

        # --- Used IPv4 addresses -> IPAddress ------------------------
        addresses = self._get_all(
            session, base, version, "ipv4address",
            "ip_address,network,network_view,names,mac_address,status,"
            "types,usage,lease_state,is_conflict",
            {**view_filter, "status": "USED"},
            config.infoblox_verify_tls)
        seen_ips = set()
        for addr in addresses:
            ip = addr.get("ip_address", "")
            if not ip:
                continue
            # Belt and braces: a grid that ignores the status filter
            # must not flood the graph with unused space.
            if str(addr.get("status", "USED")).upper() != "USED":
                continue
            props = {"ipAddressValue": ip}
            names = addr.get("names") or []
            if names:
                props["name"] = names[0]
            if addr.get("mac_address"):
                props["macAddress"] = addr["mac_address"]
            if addr.get("lease_state"):
                props["leaseState"] = addr["lease_state"]
            if addr.get("is_conflict"):
                props["description"] = "IP/MAC conflict flagged by Infoblox"
            seen_ips.add(ip)
            node("IPAddress", f"ip:{ip}", **props)
            network = addr.get("network", "")
            if network in known_prefixes:
                t.add_rel("PART_OF", f"ip:{ip}", f"prefix:{network}")

        # --- Host records -> Server + Interface + IPs ----------------
        hosts = self._get_all(
            session, base, version, "record:host",
            "name,view,ipv4addrs.ipv4addr,ipv6addrs.ipv6addr,comment",
            {}, config.infoblox_verify_tls)
        for host in hosts:
            name = host.get("name", "")
            if not name:
                continue
            props = {"hostname": name}
            if host.get("comment"):
                props["description"] = host["comment"]
            node("Server", f"server:{name}", **props)
            iface_id = f"interface:{name}:host"
            node("Interface", iface_id)
            t.add_rel("HAS_INTERFACE", f"server:{name}", iface_id)
            for entry in host.get("ipv4addrs") or []:
                ip = entry.get("ipv4addr", "")
                if ip:
                    if ip not in seen_ips:
                        seen_ips.add(ip)
                        node("IPAddress", f"ip:{ip}",
                             ipAddressValue=ip)
                    t.add_rel("HAS_IP_ADDRESS", iface_id, f"ip:{ip}")
            for entry in host.get("ipv6addrs") or []:
                ip = entry.get("ipv6addr", "")
                if ip:
                    if ip not in seen_ips:
                        seen_ips.add(ip)
                        node("IPAddress", f"ip:{ip}",
                             ipAddressValue=ip)
                    t.add_rel("HAS_IP_ADDRESS", iface_id, f"ip:{ip}")

        return t

    def _get_all(self, session, base, version, obj, fields, filters,
                 verify):
        """GET one WAPI object type, following _paging to the end."""
        url = f"{base}/wapi/v{version}/{obj}"
        params = {**filters, "_return_fields": fields,
                  "_paging": 1, "_return_as_object": 1,
                  "_max_results": _PAGE_SIZE}
        items = []
        while True:
            resp = session.get(url, params=params, timeout=30,
                               verify=verify)
            if resp.status_code == 401:
                raise ConnectorError(
                    "Infoblox credentials rejected (401) — check "
                    "INFOBLOX_USERNAME / INFOBLOX_PASSWORD")
            resp.raise_for_status()
            data = resp.json()
            if isinstance(data, list):  # paging off / older WAPI
                items.extend(data)
                return items
            items.extend(data.get("result", []))
            page_id = data.get("next_page_id")
            if not page_id:
                return items
            params = {"_page_id": page_id}
