"""LibreNMS connector: observed device, interface, BGP and alert state
from a LibreNMS install — the open-source monitoring most small and
medium networks already run.

LibreNMS is the telemetry source for the small/medium tier: it polls
devices over SNMP and keeps the state the graph needs — which devices
are up, what their interfaces look like (speed, MTU, oper state), which
BGP sessions are established, and which alerts are firing. It does not
know intended state (that is NetBox's job) and it does not know the
service graph (that is Backstage / the custom-KG adapter's job); it
says what the network looks like right now, timestamped.

API (https://docs.librenms.org/API/): base ``/api/v0``, auth header
``X-Auth-Token`` (created in the LibreNMS web UI under /api-access/).
Endpoints used:
- ``GET /api/v0/devices`` — devices (device_id, hostname, status,
  hardware, serial)
- ``GET /api/v0/ports?columns=...`` — all ports (device_id, ifName,
  ifOperStatus, ifHighSpeed, ifSpeed, ifMtu, ifAlias, ifDescr)
- ``GET /api/v0/bgp`` — BGP sessions (device_id, bgpPeerIdentifier,
  bgpPeerRemoteAs, bgpPeerState)
- ``GET /api/v0/alerts?state=1`` — active alerts (device_id, rule_id,
  timestamp)

Known gaps, stated so nobody has to discover them: LibreNMS does not
report a device role, so devices land as plain NetworkDevice; port
error counters are fetched by the API but the ontology has no
error-rate property yet, so they are not carried (see docs/tiers.md);
BGP peer hostnames are not in the BGP rows, so peers are keyed by the
local device and the peer IP.
"""

from __future__ import annotations

from ..config import Config
from ..model import Topology
from .base import ConnectorError, require_env


def _int(value) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


class LibreNMSConnector:
    """LibreNMS REST API v0. Constructor accepts an injectable
    ``session`` so tests can pass a fake transport."""

    def __init__(self, session=None):
        self._session = session

    def _get(self, base: str, token: str, path: str, **params):
        session = self._session
        if session is None:
            import requests

            session = requests.Session()
        resp = session.get(f"{base}{path}",
                           headers={"X-Auth-Token": token},
                           params=params or None, timeout=30)
        if resp.status_code in (401, 403):
            raise ConnectorError(
                f"LibreNMS token rejected ({resp.status_code})")
        resp.raise_for_status()
        return resp.json()

    def discover(self, config: Config) -> Topology:
        url = require_env(config.librenms_url, "LIBRENMS_URL", "librenms")
        token = require_env(config.librenms_token, "LIBRENMS_TOKEN",
                            "librenms")
        base = url.rstrip("/")
        t = Topology()
        now = _now_iso()

        devices = self._get(base, token, "/api/v0/devices").get("devices", [])
        host_by_id: dict[str, str] = {}
        for dev in devices:
            hostname = dev.get("hostname")
            if not hostname:
                continue
            host_by_id[str(dev.get("device_id"))] = hostname
            status = {"1": "up", "0": "down"}.get(str(dev.get("status")),
                                                  "degraded")
            props = {"hostname": hostname, "status": status,
                     "discoverySource": "LibreNMS API", "confidence": 0.9,
                     "lastSeen": now}
            if dev.get("hardware"):
                props["model"] = dev["hardware"]
            if dev.get("serial"):
                props["serialNumber"] = dev["serial"]
            t.add_node("NetworkDevice", f"device:{hostname}", **props)

        ports = self._get(
            base, token, "/api/v0/ports",
            columns="device_id,ifName,ifOperStatus,ifAdminStatus,"
                    "ifHighSpeed,ifSpeed,ifMtu,ifAlias,ifDescr",
        ).get("ports", [])
        for port in ports:
            hostname = host_by_id.get(str(port.get("device_id")))
            ifname = port.get("ifName")
            if not hostname or not ifname:
                continue
            oper = str(port.get("ifOperStatus", "")).lower()
            status = {"up": "up", "down": "down"}.get(oper, "degraded")
            props = {"status": status,
                     "discoverySource": "LibreNMS API", "confidence": 0.9,
                     "lastSeen": now}
            descr = port.get("ifAlias") or port.get("ifDescr")
            if descr:
                props["description"] = descr
            if _int(port.get("ifMtu")) is not None:
                props["mtu"] = _int(port.get("ifMtu"))
            speed = _int(port.get("ifHighSpeed"))
            if speed is None and _int(port.get("ifSpeed")) is not None:
                speed = _int(port.get("ifSpeed")) // 1_000_000
            if speed is not None:
                props["speedMbps"] = speed
            iface_id = f"interface:{hostname}:{ifname}"
            t.add_node("Interface", iface_id, **props)
            t.add_rel("HAS_INTERFACE", f"device:{hostname}", iface_id)

        bgp = self._get(base, token, "/api/v0/bgp").get("bgp_sessions", [])
        for session in bgp:
            hostname = host_by_id.get(str(session.get("device_id")))
            peer_ip = session.get("bgpPeerIdentifier")
            if not hostname or not peer_ip:
                continue
            state = str(session.get("bgpPeerState", "")).lower()
            status = "up" if state == "established" else "down"
            props = {"status": status,
                     "discoverySource": "LibreNMS API", "confidence": 0.9,
                     "lastSeen": now}
            asn = _int(session.get("bgpPeerRemoteAs"))
            if asn is not None:
                props["asn"] = asn
            peer_id = f"bgp:{hostname}:{peer_ip}"
            t.add_node("BGPPeer", peer_id, **props)
            t.add_rel("HAS_BGP_SESSION", f"device:{hostname}", peer_id)

        alerts = self._get(base, token, "/api/v0/alerts",
                           state="1").get("alerts", [])
        for alert in alerts:
            hostname = host_by_id.get(str(alert.get("device_id")))
            if not hostname or not alert.get("id"):
                continue
            alert_id = f"alert:librenms-{alert['id']}"
            t.add_node(
                "Alert", alert_id,
                name=f"LibreNMS alert {alert['id']} "
                     f"(rule {alert.get('rule_id')})",
                discoverySource="LibreNMS API", confidence=0.9,
                lastSeen=_iso(alert.get("timestamp"), now))
            t.add_rel("MONITORS", alert_id, f"device:{hostname}")
        return t


def _iso(value, fallback: str) -> str:
    """LibreNMS timestamps look like "2026-12-09 10:00:00"; the graph
    wants ISO-8601. Normalize, and fall back to now when unparseable."""
    if not value:
        return fallback
    text = str(value).strip()
    if " " in text and "T" not in text:
        text = text.replace(" ", "T", 1)
    if not text.endswith("Z") and "+" not in text:
        text = text + "Z"
    return text


def _now_iso() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
