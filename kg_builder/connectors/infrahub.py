"""Infrahub connector — the graph-native source of truth.

Needs ``INFRAHUB_URL`` (e.g. http://localhost:8000),
``INFRAHUB_API_TOKEN``, and optionally ``INFRAHUB_BRANCH``
(default ``main``).

What it pulls (read-only GraphQL):
- InfraDevice -> NetworkDevice nodes (label by role), with their
  interfaces nested in the same query
- InfraInterfaceL3 -> Interface nodes with speed and IP addresses,
  linked by HAS_INTERFACE and HAS_IP_ADDRESS

Infrahub is the closest architectural cousin to this project: a
graph-native source of truth on Neo4j with a schema-first model. The
mapping is deliberately thin — Infrahub nodes become ontology nodes
with the same ids — so a team can run Infrahub as the source of truth
and agent-net-kg as the agent-consumable layer on top of it, with
drift visible where live connectors disagree.

Assumptions (confirm against ``GET /schema.graphql`` on a custom
schema): device ``role`` is an attribute with a value; interface
``speed`` is in Mbps; IP addresses come from the interface's
``ip_addresses`` relationship.
"""

from __future__ import annotations

from datetime import datetime, timezone

import requests

from ..config import Config
from ..model import Topology
from .base import Connector, ConnectorError, require_env

_ROLE_TO_LABEL = {
    "router": "Router",
    "switch": "Switch",
    "firewall": "Firewall",
    "load-balancer": "LoadBalancer",
    "access-point": "AccessPoint",
}

_STATUS = {"active": "up", "offline": "down"}

_DEVICES_QUERY = """
query {
  InfraDevice {
    edges { node {
      id
      name { value }
      status { value }
      role { value }
      interfaces { edges { node {
        id
        name { value }
        description { value }
        speed { value }
        ... on InfraInterfaceL3 {
          ip_addresses { edges { node { address { value } } } }
        }
      } } }
    } }
  }
}
"""


def _value(obj, key):
    return ((obj or {}).get(key) or {}).get("value")


def _label_for_role(role: str) -> str:
    return _ROLE_TO_LABEL.get((role or "").lower(), "NetworkDevice")


class InfrahubConnector(Connector):
    name = "infrahub"

    def __init__(self, session=None):
        # session is injectable so tests can pass a fake transport.
        self._session = session

    def discover(self, config: Config) -> Topology:
        base = require_env(config.infrahub_url, "INFRAHUB_URL",
                           "infrahub").rstrip("/")
        token = require_env(config.infrahub_api_token, "INFRAHUB_API_TOKEN",
                            "infrahub")
        branch = config.infrahub_branch or "main"
        session = self._session or requests.Session()
        seen = datetime.now(timezone.utc).isoformat()
        t = Topology()

        resp = session.post(
            f"{base}/graphql/{branch}" if branch != "main"
            else f"{base}/graphql",
            json={"query": _DEVICES_QUERY},
            headers={"Authorization": f"Bearer {token}"},
            timeout=30,
        )
        if resp.status_code in (401, 403):
            raise ConnectorError("Infrahub token rejected "
                                 f"({resp.status_code})")
        resp.raise_for_status()
        payload = resp.json()
        if payload.get("errors"):
            raise ConnectorError(
                "Infrahub GraphQL error: "
                f"{payload['errors'][0].get('message', payload['errors'][0])}")
        devices = payload.get("data", {}).get("InfraDevice", {}).get(
            "edges", [])

        for edge in devices:
            dev = edge.get("node") or {}
            name = _value(dev, "name")
            if not name:
                continue
            status = _value(dev, "status") or ""
            props = {
                "hostname": name,
                "status": _STATUS.get(status.lower(), "degraded"),
                "infrahubStatus": status,
            }
            t.add_node(_label_for_role(_value(dev, "role")),
                       f"device:{name}", discoverySource="Infrahub API",
                       confidence=0.9, lastSeen=seen, **props)
            for iedge in (dev.get("interfaces") or {}).get("edges", []):
                iface = iedge.get("node") or {}
                ifname = _value(iface, "name")
                if not ifname:
                    continue
                iprops = {}
                if _value(iface, "description"):
                    iprops["description"] = _value(iface, "description")
                if _value(iface, "speed"):
                    iprops["speedMbps"] = int(_value(iface, "speed"))
                iface_id = f"interface:{name}:{ifname}"
                t.add_node("Interface", iface_id,
                           discoverySource="Infrahub API", confidence=0.9,
                           lastSeen=seen, **iprops)
                t.add_rel("HAS_INTERFACE", f"device:{name}", iface_id)
                for aedge in (iface.get("ip_addresses") or {}).get(
                        "edges", []):
                    address = _value(aedge.get("node"), "address")
                    if not address:
                        continue
                    ip_id = f"ip:{address}"
                    t.add_node("IPAddress", ip_id, ipAddressValue=address,
                               discoverySource="Infrahub API",
                               confidence=0.9, lastSeen=seen)
                    t.add_rel("HAS_IP_ADDRESS", iface_id, ip_id)

        return t
