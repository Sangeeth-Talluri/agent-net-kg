"""Cisco Meraki Dashboard API connector.

Needs ``MERAKI_API_KEY`` (Dashboard API key with read access) and
``MERAKI_ORG_ID`` (optional — first organization is used otherwise).

What it pulls: organizations -> networks (as sites), devices (switches,
security appliances, APs), and LLDP/CDP neighbors per device, which
become CONNECTS_TO relationships. This is the fastest path to a real
topology for a Meraki shop: one API key, no on-prem collector.
"""

from __future__ import annotations

import requests

from ..config import Config
from ..model import Topology
from .base import Connector, ConnectorError, require_env

BASE = "https://api.meraki.com/api/v1"


def _label_for_model(model: str) -> str:
    model = (model or "").upper()
    if model.startswith("MX"):
        return "Firewall"
    if model.startswith("MS"):
        return "Switch"
    if model.startswith("MR"):
        return "AccessPoint"
    if model.startswith("MG"):
        return "SDWANEdge"
    if model.startswith("MV"):
        return "AccessPoint"
    return "NetworkDevice"


class MerakiConnector(Connector):
    name = "meraki"

    def discover(self, config: Config) -> Topology:
        key = require_env(config.meraki_api_key, "MERAKI_API_KEY", "meraki")
        session = requests.Session()
        session.headers.update(
            {"X-Cisco-Meraki-API-Key": key, "Accept": "application/json"}
        )

        def get(path: str):
            resp = session.get(f"{BASE}{path}", timeout=30)
            if resp.status_code == 401:
                raise ConnectorError("Meraki API key rejected (401)")
            resp.raise_for_status()
            return resp.json()

        orgs = get("/organizations")
        org_id = config.meraki_org_id or (orgs[0]["id"] if orgs else "")
        if not org_id:
            raise ConnectorError("no Meraki organization found")

        t = Topology()
        networks = get(f"/organizations/{org_id}/networks")
        network_names = {}
        for net in networks:
            net_id = f"site:meraki-{net['id']}"
            network_names[net["id"]] = net_id
            t.add_node("Site", net_id, name=net.get("name", net["id"]),
                       labels=["Site"])

        devices = get(f"/organizations/{org_id}/devices")
        for dev in devices:
            dev_id = f"device:meraki-{dev.get('serial') or dev.get('name')}"
            t.add_node(
                _label_for_model(dev.get("model", "")),
                dev_id,
                labels=["NetworkDevice"],
                hostname=dev.get("name", ""),
                model=dev.get("model", ""),
                serialNumber=dev.get("serial", ""),
                ipAddressValue=dev.get("lanIp", ""),
                discoverySource="Meraki API",
                confidence=0.95,
            )
            net_id = network_names.get(dev.get("networkId", ""))
            if net_id:
                t.add_rel("LOCATED_AT", dev_id, net_id)

            # LLDP/CDP neighbors -> CONNECTS_TO
            try:
                neighbors = get(
                    f"/networks/{dev.get('networkId')}/devices/"
                    f"{dev.get('serial')}/lldpCdp"
                )
            except requests.HTTPError:
                continue
            for entry in neighbors if isinstance(neighbors, list) else []:
                for proto in ("lldp", "cdp"):
                    info = entry.get(proto) or {}
                    peer_name = info.get("systemName")
                    if not peer_name:
                        continue
                    peer_id = f"device:meraki-{peer_name}"
                    if peer_id not in t.node_ids():
                        t.add_node("NetworkDevice", peer_id,
                                   hostname=peer_name,
                                   discoverySource="Meraki LLDP/CDP",
                                   confidence=0.8)
                    t.add_rel("CONNECTS_TO", dev_id, peer_id)
                    t.add_rel("CONNECTS_TO", peer_id, dev_id)
        return t
