"""BGP sessions from a JSON file (``KG_BGP_FILE``).

Format:
```json
{
  "sessions": [
    {
      "local_router": "core-rtr-dal-01",
      "remote_router": "eqx-router-01",
      "remote_asn": 64512,
      "prefixes": ["10.0.0.0/8"],
      "state": "established"
    }
  ]
}
```

``state`` is one of ``established`` | ``flapping`` | ``down``. This is
the pragmatic way to get BGP into the graph today; a BMP feed from your
routers (or a route-server scrape) can replace the file later without
changing anything downstream — the loader and queries only see BGPPeer
nodes.
"""

from __future__ import annotations

import json

from ..config import Config
from ..model import Topology
from .base import Connector, ConnectorError, require_env

_STATE_TO_STATUS = {
    "established": "up",
    "flapping": "flapping",
    "down": "down",
}


class BGPConnector(Connector):
    name = "bgp"

    def discover(self, config: Config) -> Topology:
        path = require_env(config.bgp_file, "KG_BGP_FILE", "bgp")
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        except FileNotFoundError as exc:
            raise ConnectorError(f"BGP file not found: {path}") from exc
        except json.JSONDecodeError as exc:
            raise ConnectorError(f"BGP file is not valid JSON: {exc}") from exc

        t = Topology()
        for session in data.get("sessions", []):
            local = session.get("local_router", "")
            remote = session.get("remote_router", "")
            peer_id = f"bgp:{local}-{remote}"
            status = _STATE_TO_STATUS.get(
                str(session.get("state", "")).lower(), "degraded"
            )
            t.add_node(
                "BGPPeer", peer_id,
                status=status,
                asn=session.get("remote_asn"),
                discoverySource="BGP file", confidence=0.9,
            )
            for router in (local, remote):
                router_id = f"device:{router}"
                if router_id not in t.node_ids():
                    t.add_node("Router", router_id,
                               labels=["NetworkDevice"], hostname=router,
                               discoverySource="BGP file", confidence=0.7)
                t.add_rel("HAS_BGP_SESSION", router_id, peer_id)
            t.add_rel("PEERS_WITH", f"device:{local}", f"device:{remote}")
            t.add_rel("PEERS_WITH", f"device:{remote}", f"device:{local}")
            for prefix in session.get("prefixes", []):
                prefix_id = f"prefix:{prefix}"
                if prefix_id not in t.node_ids():
                    t.add_node("IPPrefix", prefix_id, cidr=prefix)
                t.add_rel("ADVERTISES", f"device:{local}", prefix_id)
        return t
