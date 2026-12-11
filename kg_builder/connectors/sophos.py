"""Sophos Firewall connector: firewall, interfaces, zones, firewall
rules, NAT rules and IPsec VPN connections from SFOS 23 via the
local REST API.

Sophos is rank #19 in the connector map (``docs/connectors.md``).
The trap, verified against Sophos' own docs on Dec 11, 2026: the
local REST API exists only from SFOS 23.0 (GA 2026-11-04). Older
SFOS releases expose only the XML API
(``POST /webconsole/APIController``), which this connector does not
speak — a pre-23 firewall will 404 every collection and discovery
fails with that explanation rather than an empty graph.

API (Sophos Firewall API Reference + SFOS 23.0 help, verified live
Dec 11, 2026): base ``https://<host>:<admin-port>/api/firewall-config/v1``
(admin port 4444 by default), ``Authorization: Bearer <api-key>``
where the key is generated per-administrator under Administration >
API access (API access is off by default, restricted to allowed IP
hosts; keys inherit the creator's profile permissions, live one
year — use a dedicated least-privilege administrator). The
reference is generated from the official OpenAPI 3.0 spec; the
on-box ``OpenAPI.yaml`` download is authoritative for a given
build. Verified example operations include
``GET /malware-protection/settings`` and
``GET /system/security-updates``.

What is NOT verified: the full endpoint catalogue is not publicly
indexed — Sophos' reference portal renders it, but the collection
paths below follow the documented naming convention ("endpoint
names generally match the terms used in the web admin console",
kebab-case, module-prefixed as in the verified examples) and have
not been confirmed against a live SFOS 23 box or its OpenAPI.yaml.
Each collection is therefore 404-tolerant on its own, field parsing
accepts the plausible camelCase aliases, and if *every* collection
404s discovery raises instead of returning an empty graph. Confirm
the paths against your firewall's downloaded OpenAPI.yaml before
trusting a silent partial result.

Collections read (read-only GETs only):
- ``/networking/interfaces`` — interfaces with zone, IPs, MTU.
  The REST API is a configuration API and Sophos lists status
  information as unsupported in SFOS 23.0, so an interface carries
  status only when the payload reports one (link/oper state, or
  disabled); otherwise no status is invented.
- ``/networking/zones`` — network zones (SecurityZone).
- ``/rules/firewall-rules`` — firewall rules under one
  FirewallPolicy; an enabled accept rule mints zone-to-zone
  DEPENDS_ON (the NSX precedent). Rule groups are unsupported in
  the v23 REST API (vendor-stated), so grouping is not carried.
- ``/nat/nat-rules`` — NAT rules (NATRule) with original/translated
  source and destination where reported.
- ``/vpn/ipsec-connections`` — IPsec connections as VPNTunnel
  nodes. Status honesty: ``up`` only when the payload reports an
  active/connected state, ``down`` when disabled or reported
  disconnected, otherwise ``degraded`` (configured, state unknown
  — Link nodes must carry a status and unknown is never ``up``).
  IPsec routes are vendor-listed as unsupported in v23 REST.

Known gaps: no live Sophos firewall was available — fake-transport
tested, shapes from vendor docs as above. Device identity
(hostname/model/firmware) has no verified endpoint, so the
Firewall node is named from the configured URL host; no model or
firmware version is invented. Host/service objects, users/groups,
web/application/IPS policies, SD-WAN profiles (unsupported in v23
REST), SSL VPN, RED, wireless, HA state and logs are not carried;
object names appear in rule descriptions instead. Sophos Central
(Fusion) management is a different API and is not covered.
"""

from __future__ import annotations

from urllib.parse import urlparse

from ..config import Config
from ..model import Topology
from .base import ConnectorError, require_env

SOURCE = "Sophos Firewall SFOS 23 REST API"

_COLLECTIONS = {
    "interfaces": "/networking/interfaces",
    "zones": "/networking/zones",
    "rules": "/rules/firewall-rules",
    "nat": "/nat/nat-rules",
    "vpn": "/vpn/ipsec-connections",
}


def _items(payload) -> list[dict]:
    """Unwrap a collection payload: bare list, or a dict wrapping
    the list under items/data/results, or a single object."""
    if isinstance(payload, list):
        return [p for p in payload if isinstance(p, dict)]
    if isinstance(payload, dict):
        for key in ("items", "data", "results", "objects"):
            value = payload.get(key)
            if isinstance(value, list):
                return [p for p in value if isinstance(p, dict)]
        return [payload] if payload else []
    return []


def _text(row: dict, *keys: str) -> str:
    for key in keys:
        value = row.get(key)
        if isinstance(value, dict):
            value = value.get("name") or value.get("value") or ""
        if isinstance(value, list):
            value = value[0] if value else ""
            if isinstance(value, dict):
                value = value.get("name") or value.get("value") or ""
        if value not in (None, ""):
            return str(value)
    return ""


def _texts(row: dict, *keys: str) -> list[str]:
    out: list[str] = []
    for key in keys:
        value = row.get(key)
        if value in (None, ""):
            continue
        for item in value if isinstance(value, list) else [value]:
            if isinstance(item, dict):
                item = item.get("name") or item.get("value") or ""
            if item not in (None, ""):
                out.append(str(item))
        if out:
            break
    return out


def _enabled(row: dict) -> bool | None:
    for key in ("enabled", "enable", "isEnabled"):
        if isinstance(row.get(key), bool):
            return row[key]
    status = _text(row, "status", "state").lower()
    if status in ("enabled", "enable", "on", "active-rule"):
        return True
    if status in ("disabled", "disable", "off"):
        return False
    return None


class SophosConnector:
    """Sophos Firewall (SFOS 23+) via the local REST API.
    Constructor accepts an injectable ``session`` for tests."""

    def __init__(self, session=None):
        self._session = session

    def _get(self, base: str, key: str, verify: bool, path: str):
        """GET one collection; None on 404 (path absent on this
        build / pre-23 firmware), ConnectorError on auth failure."""
        session = self._session
        if session is None:
            import requests

            session = requests.Session()
        resp = session.get(
            f"{base}{path}",
            headers={"Accept": "application/json",
                     "Authorization": f"Bearer {key}"},
            timeout=60,
            verify=verify,
        )
        if resp.status_code in (401, 403):
            raise ConnectorError(
                "Sophos API key rejected "
                f"({resp.status_code}) — check the key, its "
                "administrator profile permissions, expiry (keys "
                "live one year), and that API access is on with "
                "this host in Allowed IP hosts")
        if resp.status_code == 404:
            return None
        resp.raise_for_status()
        try:
            return resp.json()
        except ValueError as exc:
            raise ConnectorError(
                f"Sophos {path} returned non-JSON output") from exc

    def discover(self, config: Config) -> Topology:
        url = require_env(config.sophos_url, "SOPHOS_URL", "sophos")
        key = require_env(config.sophos_api_key, "SOPHOS_API_KEY",
                          "sophos")
        base = url.rstrip("/")
        if not base.endswith("/api/firewall-config/v1"):
            base = f"{base}/api/firewall-config/v1"
        verify = config.sophos_verify_tls
        hostname = urlparse(url).hostname or "sophos"
        t = Topology()
        common = {"discoverySource": SOURCE, "confidence": 0.9,
                  "lastSeen": _now_iso()}

        payloads = {}
        for name, path in _COLLECTIONS.items():
            payloads[name] = self._get(base, key, verify, path)
        if all(p is None for p in payloads.values()):
            raise ConnectorError(
                "Sophos REST API: every collection returned 404. "
                "The local REST API exists only on SFOS 23.0+ "
                "(older releases have only the XML API), API "
                "access must be turned on under Administration > "
                "API access, and the collection paths should be "
                "confirmed against the firewall's downloaded "
                "OpenAPI.yaml")

        fw_id = f"device:{hostname}"
        t.add_node("Firewall", fw_id, labels=["NetworkDevice"],
                   hostname=hostname, status="up",
                   description="Sophos Firewall (SFOS 23 REST API; "
                               "identity from configured URL — no "
                               "verified device-info endpoint)",
                   **common)
        policy_id = f"policy:{hostname}:firewall-rules"
        t.add_node("FirewallPolicy", policy_id,
                   name="firewall rules",
                   description="Sophos firewall rules (configured "
                               "state; rule groups unsupported in "
                               "v23 REST)",
                   **common)
        t.add_rel("APPLIES_TO", policy_id, fw_id)

        # --- Zones -------------------------------------------------
        zone_types = {}
        for row in _items(payloads["zones"]):
            zname = _text(row, "name", "zoneName")
            if zname:
                zone_types[zname] = _text(row, "type", "zoneType")
        zone_ids: dict[str, str] = {}

        def zone_id(name: str) -> str:
            if name not in zone_ids:
                zid = f"zone:{hostname}:{name}"
                zone_ids[name] = zid
                props = {"name": name, **common}
                if zone_types.get(name):
                    props["description"] = \
                        f"zone type {zone_types[name]}"
                t.add_node("SecurityZone", zid, **props)
            return zone_ids[name]

        for zname in zone_types:
            zone_id(zname)

        # --- Interfaces ---------------------------------------------
        for row in _items(payloads["interfaces"]):
            name = _text(row, "name", "interfaceName", "hardwareName",
                         "hardware")
            if not name:
                continue
            iface_id = f"interface:{hostname}:{name}"
            props = dict(common)
            status = _interface_status(row)
            if status:
                props["status"] = status
            mtu = _text(row, "mtu", "MTU")
            if mtu.isdigit():
                props["mtu"] = int(mtu)
            desc = []
            zone = _text(row, "zone", "networkZone", "zoneName")
            if zone:
                desc.append(f"zone {zone}")
            if _enabled(row) is False:
                desc.append("[disabled]")
            if desc:
                props["description"] = "; ".join(desc)
            t.add_node("Interface", iface_id, **props)
            t.add_rel("HAS_INTERFACE", fw_id, iface_id)
            if zone:
                t.add_rel("IN_ZONE", iface_id, zone_id(zone))
            for addr in _interface_ips(row):
                ip_id = f"ip:{addr}"
                t.add_node("IPAddress", ip_id, ipAddressValue=addr,
                           **common)
                t.add_rel("HAS_IP_ADDRESS", iface_id, ip_id)

        # --- Firewall rules ------------------------------------------
        for row in _items(payloads["rules"]):
            name = _text(row, "name", "ruleName")
            if not name:
                continue
            action = _text(row, "action").lower() or "accept"
            enabled = _enabled(row)
            props = {"action": action, "name": name, **common}
            src_zones = _texts(row, "sourceZones", "sourceZone",
                               "srcZones")
            dst_zones = _texts(row, "destinationZones",
                               "destinationZone", "dstZones")
            desc = _rule_description(row, src_zones, dst_zones,
                                     enabled)
            if desc:
                props["description"] = desc
            rule_id = f"rule:{hostname}:{name}"
            t.add_node("FirewallRule", rule_id, **props)
            t.add_rel("ENFORCED_BY", rule_id, policy_id)
            if enabled is not False and action in ("accept", "allow",
                                                   "permit"):
                for src in src_zones:
                    for dst in dst_zones:
                        if src.lower() != "any" \
                                and dst.lower() != "any" \
                                and src != dst:
                            t.add_rel("DEPENDS_ON", zone_id(src),
                                      zone_id(dst))

        # --- NAT rules ------------------------------------------------
        for row in _items(payloads["nat"]):
            name = _text(row, "name", "ruleName")
            if not name:
                continue
            props = {"action": "nat", "name": name, **common}
            src = _text(row, "translatedSource", "snat",
                        "sourceTranslation")
            dst = _text(row, "translatedDestination", "dnat",
                        "destinationTranslation")
            if src:
                props["sourceTranslation"] = src
            if dst:
                props["destinationTranslation"] = dst
            desc = _nat_description(row, _enabled(row))
            if desc:
                props["description"] = desc
            nat_id = f"nat:{hostname}:{name}"
            t.add_node("NATRule", nat_id, labels=["FirewallRule"],
                       **props)
            t.add_rel("ENFORCED_BY", nat_id, policy_id)

        # --- IPsec VPN connections ------------------------------------
        for row in _items(payloads["vpn"]):
            name = _text(row, "name", "connectionName")
            if not name:
                continue
            props = {"status": _vpn_status(row), **common}
            detail = []
            peer = _text(row, "remoteGateway", "gateway", "peer",
                         "remoteAddress", "remoteHost")
            if peer:
                detail.append(f"peer {peer}")
            local = _texts(row, "localSubnets", "localSubnet",
                           "localNetworks")
            remote = _texts(row, "remoteSubnets", "remoteSubnet",
                            "remoteNetworks")
            if local or remote:
                detail.append(
                    f"{', '.join(local) or 'any'} <-> "
                    f"{', '.join(remote) or 'any'}")
            if _enabled(row) is False:
                detail.append("[disabled]")
            elif props["status"] == "degraded":
                detail.append("configured; tunnel state not "
                              "reported by the config API")
            if detail:
                props["description"] = "; ".join(detail)
            tunnel_id = f"link:{hostname}:{name}"
            t.add_node("VPNTunnel", tunnel_id, labels=["Link"],
                       **props)
            t.add_rel("TERMINATES_AT", tunnel_id, fw_id)
        return t


def _interface_status(row: dict) -> str:
    """Status only from reported state; '' when unreported (the
    config API does not promise live status in SFOS 23.0)."""
    if _enabled(row) is False:
        return "down"
    state = _text(row, "linkStatus", "operStatus", "status",
                  "state", "connectionStatus").lower()
    if state in ("up", "connected", "active", "online"):
        return "up"
    if state in ("down", "disconnected", "inactive", "offline",
                 "disabled"):
        return "down"
    if state:
        return "degraded"
    return ""


def _interface_ips(row: dict) -> list[str]:
    addrs: list[str] = []
    for key in ("ipv4", "ipv6", "ipConfiguration"):
        section = row.get(key)
        if isinstance(section, dict):
            addr = _text(section, "address", "ipAddress", "ip")
            if addr:
                addrs.append(addr.split("/")[0])
    for key in ("ipAddress", "ipv4Address", "ipv6Address", "address"):
        addr = _text(row, key)
        if addr:
            addrs.append(addr.split("/")[0])
    seen: list[str] = []
    for addr in addrs:
        if addr and addr not in ("0.0.0.0", "::") and addr not in seen:
            seen.append(addr)
    return seen


def _vpn_status(row: dict) -> str:
    if _enabled(row) is False:
        return "down"
    state = _text(row, "connectionStatus", "tunnelStatus", "status",
                  "state").lower()
    if state in ("active", "connected", "up", "established"):
        return "up"
    if state in ("inactive", "disconnected", "down", "disabled"):
        return "down"
    return "degraded"


def _rule_description(row, src_zones, dst_zones, enabled) -> str:
    parts = []
    if src_zones or dst_zones:
        parts.append(f"{', '.join(src_zones) or 'any'} -> "
                     f"{', '.join(dst_zones) or 'any'}")
    sources = _texts(row, "sourceNetworks", "sourceNetwork",
                     "sources")
    dests = _texts(row, "destinationNetworks",
                   "destinationNetwork", "destinations")
    if sources or dests:
        parts.append(f"{', '.join(sources) or 'any'} -> "
                     f"{', '.join(dests) or 'any'}")
    services = _texts(row, "services", "service")
    if services:
        parts.append(f"service: {', '.join(services)}")
    if enabled is False:
        parts.append("[disabled]")
    return "; ".join(parts)


def _nat_description(row, enabled) -> str:
    parts = []
    original_src = _texts(row, "originalSource", "sourceNetworks",
                          "sourceNetwork")
    original_dst = _texts(row, "originalDestination",
                          "destinationNetworks", "destinationNetwork")
    if original_src or original_dst:
        parts.append(f"{', '.join(original_src) or 'any'} -> "
                     f"{', '.join(original_dst) or 'any'}")
    fw_rule = _text(row, "firewallRule", "linkedFirewallRule",
                    "firewallRuleName")
    if fw_rule:
        parts.append(f"linked firewall rule {fw_rule}")
    if enabled is False:
        parts.append("[disabled]")
    return "; ".join(parts)


def _now_iso() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
