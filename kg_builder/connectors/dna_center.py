"""Cisco DNA Center Intent API connector.

Needs ``DNAC_HOST``, ``DNAC_USERNAME``, ``DNAC_PASSWORD``. Uses the
Intent APIs: network-device inventory and the physical topology, which
already contains the device graph — no LLDP parsing required.

TLS verification is on by default. DNA Center commonly uses a
self-signed certificate; if yours does, set ``DNAC_VERIFY_TLS=false``
until it has a proper certificate (the connector warns when it is off).
"""

from __future__ import annotations

import warnings

import requests
from requests.auth import HTTPBasicAuth

from ..config import Config
from ..model import Topology
from .base import Connector, ConnectorError, require_env


def _label_for_family(family: str) -> str:
    family = (family or "").lower()
    if "switch" in family:
        return "Switch"
    if "router" in family:
        return "Router"
    if "wireless controller" in family:
        return "WirelessController"
    if "access point" in family:
        return "AccessPoint"
    if "firewall" in family:
        return "Firewall"
    return "NetworkDevice"


class DNACenterConnector(Connector):
    name = "dna_center"

    def discover(self, config: Config) -> Topology:
        host = require_env(config.dnac_host, "DNAC_HOST", "dna_center")
        username = require_env(config.dnac_username, "DNAC_USERNAME", "dna_center")
        password = require_env(config.dnac_password, "DNAC_PASSWORD", "dna_center")
        base = f"https://{host}"
        session = requests.Session()
        session.verify = config.dnac_verify_tls
        if not config.dnac_verify_tls:
            warnings.warn(
                "DNAC_VERIFY_TLS=false: TLS verification is off for "
                "DNA Center. Only use this for a DNAC instance you "
                "control, and only until it has a proper certificate.",
                stacklevel=2,
            )

        token_resp = session.post(
            f"{base}/dna/system/api/v1/auth/token",
            auth=HTTPBasicAuth(username, password),
            timeout=30,
        )
        if token_resp.status_code == 401:
            raise ConnectorError("DNA Center credentials rejected (401)")
        token_resp.raise_for_status()
        session.headers.update({"X-Auth-Token": token_resp.json()["Token"]})

        def get(path: str):
            resp = session.get(f"{base}{path}", timeout=30)
            resp.raise_for_status()
            return resp.json().get("response", [])

        t = Topology()
        devices = get("/dna/intent/api/v1/network-device")
        node_ids = {}
        for dev in devices:
            hostname = dev.get("hostname") or dev.get("managementIpAddress", "")
            dev_id = f"device:dnac-{dev.get('id') or hostname}"
            node_ids[dev.get("id")] = dev_id
            t.add_node(
                _label_for_family(dev.get("family", "")),
                dev_id,
                labels=["NetworkDevice"],
                hostname=hostname,
                model=dev.get("platformId", ""),
                serialNumber=dev.get("serialNumber", ""),
                firmwareVersion=dev.get("softwareVersion", ""),
                ipAddressValue=dev.get("managementIpAddress", ""),
                discoverySource="DNA Center",
                confidence=0.95,
            )

        topology = get("/dna/intent/api/v1/topology/physical-topology")
        # The endpoint returns a single object with nodes/links, not a list.
        if isinstance(topology, dict):
            nodes = topology.get("nodes", [])
            links = topology.get("links", [])
            for node in nodes:
                node_id = node.get("id")
                if node_id and node_id not in node_ids:
                    dev_id = f"device:dnac-{node_id}"
                    node_ids[node_id] = dev_id
                    t.add_node("NetworkDevice", dev_id,
                               hostname=node.get("label", node_id),
                               discoverySource="DNA Center topology",
                               confidence=0.8)
            for link in links:
                src = node_ids.get(link.get("source"))
                dst = node_ids.get(link.get("target"))
                if src and dst:
                    t.add_rel("CONNECTS_TO", src, dst)
                    t.add_rel("CONNECTS_TO", dst, src)
        return t
