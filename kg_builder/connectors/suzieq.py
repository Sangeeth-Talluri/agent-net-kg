"""Suzieq connector — the evidence feed.

Needs ``SUZIEQ_URL`` (the Suzieq REST API base, e.g.
https://suzieq.example.com:8000) and ``SUZIEQ_API_KEY``.

What it pulls (read-only, REST API v2 ``/api/v2/{table}/show``):
- device table -> NetworkDevice nodes (status alive/dead/neverpoll)
- interfaces table -> Interface nodes with oper state, MTU, and speed,
  linked to their device by HAS_INTERFACE
- bgp table -> BGPPeer nodes with session state, linked by
  HAS_BGP_SESSION

Why this matters: NetBox says what the network *should* look like;
Suzieq says what it *does* look like, right now, timestamped. That
observed state is the evidence the agent's hypotheses cite — a
flapping BGP peer is a Suzieq row with state NotEstd, not a guess.
Every node carries ``discoverySource "Suzieq API"``,
``confidence 0.95`` (live observed state), and ``lastSeen`` from the
row's own timestamp when present.
"""

from __future__ import annotations

from datetime import datetime, timezone

import requests

from ..config import Config
from ..model import Topology
from .base import Connector, ConnectorError, require_env

_DEVICE_STATUS = {"alive": "up", "dead": "down", "neverpoll": "degraded"}
_BGP_STATUS = {"established": "up", "notestd": "down"}


def _last_seen(row: dict, now: str) -> str:
    ts = row.get("timestamp")
    if ts:
        try:
            return datetime.fromtimestamp(
                int(ts) / 1000, tz=timezone.utc).isoformat()
        except (ValueError, TypeError, OSError):
            pass
    return now


def _rows(payload):
    """Unwrap a Suzieq show response: a bare list, or an object
    carrying the rows under data / result / rows."""
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        for key in ("data", "result", "rows"):
            if isinstance(payload.get(key), list):
                return payload[key]
    return []


class SuzieqConnector(Connector):
    name = "suzieq"

    def __init__(self, session=None):
        # session is injectable so tests can pass a fake transport.
        self._session = session

    def discover(self, config: Config) -> Topology:
        base = require_env(config.suzieq_url, "SUZIEQ_URL", "suzieq").rstrip("/")
        key = require_env(config.suzieq_api_key, "SUZIEQ_API_KEY", "suzieq")
        session = self._session or requests.Session()
        now = datetime.now(timezone.utc).isoformat()
        t = Topology()

        def get(table: str):
            resp = session.get(f"{base}/api/v2/{table}/show",
                               params={"access_token": key}, timeout=30)
            if resp.status_code in (401, 403):
                raise ConnectorError("Suzieq API key rejected "
                                     f"({resp.status_code})")
            resp.raise_for_status()
            return _rows(resp.json())

        def node(label, node_id, row, **props):
            t.add_node(label, node_id, discoverySource="Suzieq API",
                       confidence=0.95,
                       lastSeen=_last_seen(row, now), **props)

        for dev in get("device"):
            hostname = dev.get("hostname")
            if not hostname:
                continue
            props = {
                "hostname": hostname,
                "status": _DEVICE_STATUS.get(
                    str(dev.get("status", "")).lower(), "degraded"),
            }
            if dev.get("vendor"):
                props["vendorName"] = dev["vendor"]
            if dev.get("model"):
                props["model"] = dev["model"]
            node("NetworkDevice", f"device:{hostname}", dev, **props)

        for iface in get("interfaces"):
            hostname, ifname = iface.get("hostname"), iface.get("ifname")
            if not hostname or not ifname:
                continue
            props = {
                "status": {"up": "up", "down": "down"}.get(
                    str(iface.get("state", "")).lower(), "degraded"),
            }
            if iface.get("description"):
                props["description"] = iface["description"]
            if iface.get("mtu"):
                props["mtu"] = int(iface["mtu"])
            if iface.get("speed"):
                props["speedMbps"] = int(iface["speed"])
            node("Interface", f"interface:{hostname}:{ifname}",
                 iface, **props)
            t.add_rel("HAS_INTERFACE", f"device:{hostname}",
                      f"interface:{hostname}:{ifname}")

        for peer in get("bgp"):
            hostname, peer_id = peer.get("hostname"), peer.get("peer")
            if not hostname or not peer_id:
                continue
            props = {
                "status": _BGP_STATUS.get(
                    str(peer.get("state", "")).lower(), "down"),
            }
            if peer.get("asn"):
                props["asn"] = int(peer["asn"])
            node("BGPPeer", f"bgp:{hostname}:{peer_id}", peer, **props)
            t.add_rel("HAS_BGP_SESSION", f"device:{hostname}",
                      f"bgp:{hostname}:{peer_id}")

        return t
