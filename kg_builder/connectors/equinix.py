"""Equinix Fabric API connector.

Needs ``EQUINIX_CLIENT_ID`` and ``EQUINIX_CLIENT_SECRET`` (a Fabric API
client-credentials app). Pulls Fabric connections and ports: the
interconnection layer — cross-connects, cloud on-ramps, and carrier
links — which is where on-prem meets cloud.

Fabric API v4: OAuth2 client credentials, then
``GET /fabric/v4/connections`` and ``GET /fabric/v4/ports``.
"""

from __future__ import annotations

import requests

from ..config import Config
from ..model import Topology
from .base import Connector, ConnectorError, require_env

AUTH_URL = "https://api.equinix.com/oauth2/v1/token"
API = "https://api.equinix.com/fabric/v4"


def _state_to_status(state: str) -> str:
    state = (state or "").upper()
    if state in ("ACTIVE", "PROVISIONED"):
        return "up"
    if state in ("DEPROVISIONED", "DEPROVISIONING", "FAILED"):
        return "down"
    return "degraded"


def _endpoint_label(access_point: dict) -> str:
    ap_type = (access_point or {}).get("type", "").upper()
    if ap_type == "CLOUD_ROUTER":
        return "CloudRouter"
    if ap_type == "COLO":
        return "ColocationFacility"
    return "NetworkDevice"


class EquinixConnector(Connector):
    name = "equinix"

    def discover(self, config: Config) -> Topology:
        client_id = require_env(
            config.equinix_client_id, "EQUINIX_CLIENT_ID", "equinix"
        )
        client_secret = require_env(
            config.equinix_client_secret, "EQUINIX_CLIENT_SECRET", "equinix"
        )
        token_resp = requests.post(
            AUTH_URL,
            data={
                "grant_type": "client_credentials",
                "client_id": client_id,
                "client_secret": client_secret,
            },
            timeout=30,
        )
        if token_resp.status_code in (400, 401):
            raise ConnectorError("Equinix client credentials rejected")
        token_resp.raise_for_status()
        headers = {
            "Authorization": f"Bearer {token_resp.json()['access_token']}",
            "Content-Type": "application/json",
        }

        t = Topology()

        def get(path: str):
            resp = requests.get(f"{API}{path}", headers=headers, timeout=30)
            resp.raise_for_status()
            return resp.json().get("data", [])

        def endpoint_node(access_point: dict) -> str | None:
            ap = access_point or {}
            router = ap.get("router") or {}
            port = ap.get("port") or {}
            uuid = router.get("uuid") or port.get("uuid")
            if not uuid:
                return None
            node_id = f"device:eqx-{uuid}"
            if node_id not in t.node_ids():
                # No human name is available for a Fabric endpoint, so the
                # endpoint uuid is the hostname: SHACL requires every
                # device to be identifiable.
                t.add_node(_endpoint_label(ap), node_id,
                           labels=["NetworkDevice"],
                           hostname=uuid,
                           discoverySource="Equinix Fabric API",
                           confidence=0.9)
            return node_id

        for conn in get("/connections?limit=100"):
            link_id = f"link:eqx-{conn.get('uuid')}"
            t.add_node(
                "EquinixFabricLink", link_id,
                labels=["CloudInterconnect", "Link"],
                circuitId=conn.get("uuid", ""),
                bandwidthMbps=int(conn.get("bandwidth") or 0),
                status=_state_to_status(conn.get("state", "")),
                discoverySource="Equinix Fabric API",
                confidence=0.95,
            )
            for side in ("aSide", "zSide"):
                node_id = endpoint_node(
                    (conn.get(side) or {}).get("accessPoint") or {}
                )
                if node_id:
                    t.add_rel("TERMINATES_AT", link_id, node_id)

        for port in get("/ports?limit=100"):
            port_id = f"interface:eqx-{port.get('uuid')}"
            t.add_node(
                "Interface", port_id,
                name=port.get("name", ""),
                status=_state_to_status(
                    (port.get("operation") or {}).get("operationalStatus", "")
                ),
                discoverySource="Equinix Fabric API",
                confidence=0.9,
            )
        return t
